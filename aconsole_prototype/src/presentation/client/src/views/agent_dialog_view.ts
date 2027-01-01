/** Provider-independent conversation surface, fed by the daemon's atomic snapshots. */
export interface DialogEntry {
  readonly id: string;
  readonly kind: "user" | "assistant" | "tool";
  readonly text: string;
  readonly name: string;
  readonly status: string;
  readonly output: string;
}

interface PendingRequest {
  readonly title: string;
  readonly payload: unknown;
  readonly approval: boolean;
}

export interface DialogSnapshot {
  readonly provider_id?: string;
  readonly agent_kind?: string;
  readonly truncated?: boolean;
  readonly model?: string;
  readonly mode?: string;
  readonly modes?: readonly string[];
  readonly effort?: string;
  readonly efforts?: Readonly<Record<string, readonly string[]>>;
  readonly context?: number | null;
  readonly entries?: readonly DialogEntry[];
  readonly pending?: Readonly<Record<string, PendingRequest>>;
  readonly busy?: boolean;
  readonly started_at_ms?: number | null;
  readonly last_output_at_ms?: number | null;
  readonly ready?: boolean;
  readonly error?: string;
  readonly activity?: string;
}

type Send = (command: Record<string, unknown>) => boolean;

/** One message must fit the PTY input queue of the daemon (64 KiB) as a single JSON line. */
export const MAX_MESSAGE_BYTES = 60_000;

/** A message the agent neither shows nor works on after this long was dropped. */
const SEND_TIMEOUT_MS = 15_000;

/** The select value that reveals the field for a model name typed by hand. */
const MANUAL_MODEL = "\u0000manual";

/** A cheap change mark: streamed entries only grow, so length and tail are enough. */
function entrySig(entry: DialogEntry): string {
  return `${entry.status}|${entry.text.length}|${entry.text.slice(-24)}|${entry.output.length}|${entry.output.slice(-24)}`;
}

interface Row { readonly sig: string; readonly node: HTMLElement }

const MODE_LABELS = new Map([
  ["default", "Разработка"], ["build", "Разработка"], ["plan", "Планирование"],
  ["acceptEdits", "Автопринятие правок"], ["auto", "Автоматический"],
]);

/** Codex names its items by type; a person reads what the agent did. */
const TOOL_LABELS = new Map([
  ["commandExecution", "Команда"], ["fileChange", "Правка файлов"], ["webSearch", "Поиск в сети"],
  ["imageView", "Просмотр изображения"], ["mcpToolCall", "Инструмент MCP"],
  ["contextCompaction", "Сжатие контекста"], ["collabAgentToolCall", "Субагент"],
]);

const STATUS_LABELS = new Map([
  ["running", "в работе"], ["completed", "готово"], ["failed", "ошибка"], ["interrupted", "прервано"],
]);

function toolLabel(entry: DialogEntry): string {
  return TOOL_LABELS.get(entry.name) ?? (entry.name || "Инструмент");
}

const REQUEST_TITLES = new Map([
  ["item/commandExecution/requestApproval", "Выполнить команду?"],
  ["item/fileChange/requestApproval", "Изменить файлы?"],
  ["item/permissions/requestApproval", "Расширить права?"],
  ["Bash", "Выполнить команду?"], ["Write", "Записать файл?"], ["Edit", "Изменить файл?"],
  ["MultiEdit", "Изменить файл?"], ["NotebookEdit", "Изменить блокнот?"],
  ["WebFetch", "Открыть страницу?"], ["AskUserQuestion", "Вопрос агента"],
  ["ExitPlanMode", "Принять план и начать работу?"],
]);

/** The part of a request a person decides on: the command, the file, the reason. */
function requestGist(payload: unknown): string {
  if (typeof payload !== "object" || payload === null) return "";
  const value = payload as Record<string, unknown>;
  if (typeof value.plan === "string" && value.plan) return value.plan;
  const parts: string[] = [];
  const command = value.command;
  if (typeof command === "string") parts.push(command);
  else if (Array.isArray(command)) parts.push(command.map(String).join(" "));
  for (const key of ["file_path", "path", "url", "cwd"]) {
    const field = value[key];
    if (typeof field === "string" && field) parts.push(field);
  }
  const reason = value.reason ?? value.description;
  if (typeof reason === "string" && reason) parts.push(reason);
  return parts.join("\n");
}

function elapsedTime(start: number, now: number): string {
  const seconds = Math.max(0, Math.floor((now - start) / 1000));
  const minutes = Math.floor(seconds / 60);
  const pad = (value: number): string => String(value).padStart(2, "0");
  if (minutes >= 60) return `${Math.floor(minutes / 60)}:${pad(minutes % 60)}:${pad(seconds % 60)}`;
  return `${minutes}:${pad(seconds % 60)}`;
}

export class AgentDialogView {
  readonly element: HTMLElement;
  private readonly transcript: HTMLElement;
  private readonly activity: HTMLElement;
  private readonly activeTools: HTMLElement;
  private readonly progress: HTMLElement;
  private readonly progressStatus: HTMLElement;
  private readonly progressTime: HTMLElement;
  private readonly lastOutput: HTMLElement;
  private readonly requests: HTMLElement;
  private readonly requestVersions = new WeakMap<HTMLElement, string>();
  private readonly fault: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly model: HTMLSelectElement;
  private readonly manualModel: HTMLInputElement;
  private readonly modelNote: HTMLElement;
  private catalogModels: readonly string[] = [];
  private modelOptions = "";
  private readonly rows = new Map<string, Row>();
  private activeSig = "";
  private readonly mode: HTMLSelectElement;
  private readonly effort: HTMLSelectElement;
  private readonly sendButton: HTMLButtonElement;
  private readonly interruptButton: HTMLButtonElement;
  private readonly expanded = new Set<string>();
  private snapshot: DialogSnapshot = {};
  private running = false;
  private blocked = false;
  private sent = "";
  private sentAt = 0;
  /** The text of the message in flight, given back to the field if the agent never took it. */
  private sentText = "";
  private effortDraft: string | undefined;
  private effortOptions = "";
  private modeDraft: string | undefined;
  private modeOptions = "";
  private localFault = "";
  private activityClock: ReturnType<typeof setInterval> | undefined;
  private observedStart: number | undefined;

  constructor(host: HTMLElement, private readonly send: Send) {
    const doc = host.ownerDocument;
    this.element = doc.createElement("section");
    this.element.className = "agent-dialog";
    this.element.hidden = true;
    this.transcript = this.el("div", "agent-dialog-transcript");
    this.transcript.setAttribute("role", "log");
    this.activity = this.el("div", "agent-dialog-activity");
    this.activity.hidden = true;
    this.progress = this.el("div", "agent-dialog-progress");
    this.progressStatus = this.el("span", "agent-dialog-progress-status");
    this.progressStatus.setAttribute("role", "status");
    this.progressTime = this.el("span", "agent-dialog-progress-time");
    this.progressTime.setAttribute("role", "timer");
    this.progressTime.title = "Время с начала запроса";
    this.lastOutput = this.el("span", "agent-dialog-last-output");
    this.progress.append(this.progressStatus, this.progressTime, this.lastOutput);
    this.activeTools = this.el("div", "agent-dialog-active-tools");
    this.activity.append(this.progress, this.activeTools);
    this.requests = this.el("div", "agent-dialog-requests");
    this.fault = this.el("div", "agent-dialog-fault");
    this.fault.setAttribute("role", "status");
    const composer = this.el("form", "agent-dialog-composer");
    this.input = this.el("textarea");
    this.input.placeholder = "Введите сообщение…";
    this.input.setAttribute("aria-label", "Сообщение агенту");
    this.input.rows = 3;
    const controls = this.el("div", "agent-dialog-controls");
    const modeLabel = this.el("label", "agent-dialog-option", "Режим");
    this.mode = this.el("select");
    modeLabel.append(this.mode);
    this.mode.addEventListener("change", () => { this.modeDraft = this.mode.value; });
    const modelLabel = this.el("label", "agent-dialog-option", "Модель");
    this.model = this.el("select");
    this.model.setAttribute("aria-label", "Модель агента");
    this.manualModel = this.el("input", "agent-dialog-manual-model");
    this.manualModel.placeholder = "Имя модели";
    this.manualModel.setAttribute("aria-label", "Имя модели вручную");
    this.manualModel.hidden = true;
    this.modelNote = this.el("span", "agent-dialog-model-note", "со следующим сообщением");
    this.modelNote.hidden = true;
    modelLabel.append(this.model, this.manualModel, this.modelNote);
    const effortLabel = this.el("label", "agent-dialog-option", "Рассуждения");
    this.effort = this.el("select");
    effortLabel.append(this.effort);
    this.model.addEventListener("change", () => {
      this.effortDraft = undefined;
      this.manualModel.hidden = this.model.value !== MANUAL_MODEL;
      if (!this.manualModel.hidden) this.manualModel.focus();
      this.updateControls();
    });
    this.manualModel.addEventListener("keydown", (event) => {
      // Enter confirms the name; it must not send the message typed below.
      if (event.key === "Enter") { event.preventDefault(); this.input.focus(); }
    });
    this.manualModel.addEventListener("input", () => {
      this.effortDraft = undefined;
      this.updateControls();
    });
    this.effort.addEventListener("change", () => { this.effortDraft = this.effort.value; });
    this.sendButton = this.button("Отправить", () => this.submit());
    this.interruptButton = this.button("Прервать", () => { this.send({ type: "interrupt" }); });
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        this.submit();
      }
    });
    composer.addEventListener("submit", (event) => { event.preventDefault(); this.submit(); });
    controls.append(modeLabel, modelLabel, effortLabel, this.interruptButton, this.sendButton);
    composer.append(this.input, controls);
    this.element.append(this.transcript, this.activity, this.requests, this.fault, composer);
    host.append(this.element);
    this.updateControls();
  }

  setModels(names: readonly string[]): void {
    this.catalogModels = names;
    this.updateControls();
  }

  setState(running: boolean, blocked: boolean): void {
    this.running = running;
    this.blocked = blocked;
    if (!running && this.sent) {
      this.sent = "";
      this.effortDraft = undefined;
      this.modeDraft = undefined;
    }
    this.updateControls();
    this.updateActivity();
  }

  render(snapshot: DialogSnapshot): void {
    if (this.snapshot.agent_kind !== snapshot.agent_kind ||
        (this.snapshot.provider_id && this.snapshot.provider_id !== snapshot.provider_id)) {
      this.resetModel();
      this.effortDraft = undefined;
      this.modeDraft = undefined;
      this.observedStart = undefined;
    }
    this.snapshot = snapshot;
    if (this.sent && !snapshot.busy && snapshot.entries?.some((entry) => entry.id === this.sent)) {
      const entries = snapshot.entries;
      const unanswered = entries.at(-1)?.id === this.sent;
      if (snapshot.error && unanswered && !this.input.value) {
        // Refused before the agent answered (an unknown model, a lost CLI): keep the text.
        this.input.value = this.sentText;
      }
      this.sent = "";
      this.sentText = "";
      this.effortDraft = undefined;
      this.modeDraft = undefined;
      // The agent applied the choice and reports its own name for it ("haiku" comes back as
      // the full model id), so the list returns to the current model. A refused name stays
      // in the field to be corrected.
      if (!snapshot.error) this.resetModel();
    } else if (this.sent && !snapshot.busy && Date.now() - this.sentAt > SEND_TIMEOUT_MS) {
      // The agent refused the message without a trace: unlock the composer instead of hanging.
      if (!this.input.value) this.input.value = this.sentText;
      this.sent = "";
      this.sentText = "";
      this.showFault("Агент не принял сообщение: отправьте ещё раз");
    }
    this.updateControls();
    this.renderTranscript(snapshot.entries ?? [], snapshot.truncated === true);
    this.renderActiveTools(snapshot.entries ?? []);
    this.updateActivity();
    this.renderRequests(snapshot.pending ?? {});
    const fault = snapshot.error || this.localFault;
    if (this.fault.textContent !== fault) this.fault.textContent = fault;
  }

  /** Rebuild only the rows whose entries changed; streaming touches one row per update. */
  private renderTranscript(entries: readonly DialogEntry[], truncated: boolean): void {
    const wanted: { key: string; sig: string; build: () => HTMLElement }[] = [];
    if (truncated) {
      wanted.push({ key: "note", sig: "", build: () => this.el("p", "agent-dialog-note", "Показана последняя часть истории диалога.") });
    }
    let group: DialogEntry[] = [];
    const flushTools = (): void => {
      if (!group.length) return;
      const members = group;
      group = [];
      wanted.push({
        key: `group:${members[0]?.id ?? ""}`,
        sig: members.map((entry) => `${entry.id}:${entrySig(entry)}`).join("/"),
        build: () => this.toolGroup(members),
      });
    };
    for (const entry of entries) {
      if (entry.kind === "tool") {
        // Active calls stay in the activity strip until explicitly opened here.
        if (entry.status === "running" && !this.expanded.has(entry.id)) continue;
        group.push(entry);
      } else {
        flushTools();
        wanted.push({ key: entry.id, sig: `${entry.kind}|${entrySig(entry)}`, build: () => this.message(entry) });
      }
    }
    flushTools();
    const changed = wanted.length !== this.rows.size ||
      wanted.some(({ key, sig }) => this.rows.get(key)?.sig !== sig);
    if (!changed) return;
    const atEnd = this.transcript.scrollHeight - this.transcript.scrollTop - this.transcript.clientHeight < 60;
    const keep = new Set(wanted.map(({ key }) => key));
    for (const [key, row] of this.rows) {
      if (!keep.has(key)) { row.node.remove(); this.rows.delete(key); }
    }
    let cursor = this.transcript.firstElementChild;
    for (const { key, sig, build } of wanted) {
      let row = this.rows.get(key);
      if (row?.sig !== sig) {
        const node = build();
        if (row) {
          if (row.node === cursor) cursor = cursor.nextElementSibling;
          row.node.remove();
        }
        row = { sig, node };
        this.rows.set(key, row);
      }
      if (row.node === cursor) cursor = cursor.nextElementSibling;
      else this.transcript.insertBefore(row.node, cursor);
    }
    if (atEnd) this.transcript.scrollTop = this.transcript.scrollHeight;
  }

  private renderActiveTools(entries: readonly DialogEntry[]): void {
    const active = entries.filter((entry) => entry.kind === "tool" && entry.status === "running");
    const sig = active.map((entry) => `${entry.id}|${entry.name}|${entry.text.slice(0, 90)}`).join("/");
    if (sig === this.activeSig) return;
    this.activeSig = sig;
    this.activeTools.replaceChildren(...active.map((entry) => this.button(`◉ ${toolLabel(entry)} · ${entry.text.slice(0, 90)} ▸`, () => {
      this.expanded.add(entry.id);
      this.renderTranscript(this.snapshot.entries ?? [], this.snapshot.truncated === true);
      this.transcript.querySelector(`[data-entry="${CSS.escape(entry.id)}"]`)?.scrollIntoView({ block: "nearest" });
    })));
  }

  private message(entry: DialogEntry): HTMLElement {
    const node = this.el("article", `agent-message agent-message-${entry.kind}`);
    node.append(this.el("strong", "", entry.kind === "user" ? "Вы" : "Агент"));
    this.markdown(node, entry.text);
    return node;
  }

  private toolGroup(members: readonly DialogEntry[]): HTMLElement {
    const calls = this.el("details", "agent-tool-group");
    const key = `group:${members[0]?.id ?? ""}`;
    calls.open = this.expanded.has(key) || members.some((entry) => this.expanded.has(entry.id));
    calls.addEventListener("toggle", () => { if (calls.open) this.expanded.add(key); else this.expanded.delete(key); });
    calls.append(this.el("summary", "", `Действия инструментов · ${members.length}`), ...members.map((entry) => this.tool(entry)));
    return calls;
  }

  focus(): void { this.input.focus(); }

  dispose(): void {
    clearInterval(this.activityClock);
    this.activityClock = undefined;
  }

  private submit(): void {
    const value = this.input.value.trim();
    if (!value || this.sendButton.disabled) return;
    const id = crypto.randomUUID();
    const effort = this.effortDraft;
    const mode = this.modeDraft;
    const command = {
      type: "prompt", id, text: value, model: this.selectedModel(),
      ...(effort !== undefined && !this.effort.disabled && this.effort.value === effort ? { effort } : {}),
      ...(mode && !this.mode.disabled && this.mode.value === mode ? { mode } : {}),
    };
    if (new TextEncoder().encode(JSON.stringify(command)).length + 1 > MAX_MESSAGE_BYTES) {
      this.showFault("Сообщение слишком длинное: сократите его или передайте файлом");
      return;
    }
    if (this.send(command)) {
      this.sent = id;
      this.sentAt = Date.now();
      this.sentText = value;
      this.showFault("");
      this.input.value = "";
      this.updateControls();
      this.updateActivity();
    } else this.showFault("Не удалось отправить сообщение: нет связи с агентом");
  }

  private updateActivity(): void {
    const busy = this.snapshot.busy === true;
    this.observedStart = busy ? this.observedStart ?? Date.now() : undefined;
    const visible = this.running && !this.element.hidden && (busy || Boolean(this.sent));
    const waiting = busy && Object.keys(this.snapshot.pending ?? {}).length > 0;
    this.activity.hidden = !this.running || (!visible && this.activeTools.childElementCount === 0);
    this.progress.hidden = !visible;
    this.progress.dataset.waiting = String(waiting);
    const status = waiting ? "Ждёт вашего ответа"
      : busy ? (this.snapshot.activity === "thinking" ? "Агент рассуждает" : "Агент работает")
      : "Отправляем сообщение";
    if (this.progressStatus.textContent !== status) this.progressStatus.textContent = status;
    const timing = visible && busy;
    this.progressTime.hidden = !timing;
    this.lastOutput.hidden = !timing || this.snapshot.started_at_ms == null;
    if (timing) {
      this.tickActivity();
      this.activityClock ??= setInterval(() => { this.tickActivity(); }, 1000);
    } else {
      clearInterval(this.activityClock);
      this.activityClock = undefined;
    }
  }

  private showFault(text: string): void {
    this.localFault = text;
    const shown = this.snapshot.error || text;
    if (this.fault.textContent !== shown) this.fault.textContent = shown;
  }

  private tickActivity(): void {
    const now = Date.now();
    const start = this.snapshot.started_at_ms ?? this.observedStart ?? now;
    this.progressTime.textContent = elapsedTime(start, now);
    const last = this.snapshot.last_output_at_ms;
    this.lastOutput.textContent = this.snapshot.activity === "thinking" ? ""
      : last == null ? "Пока без вывода"
      : `Последний вывод ${elapsedTime(last, now)} назад`;
  }

  private updateControls(): void {
    const enabled = this.running && !this.blocked && this.snapshot.ready === true;
    this.sendButton.disabled = !enabled || this.snapshot.busy === true || Boolean(this.sent);
    this.interruptButton.disabled = !enabled || this.snapshot.busy !== true;
    this.input.disabled = !enabled;
    const hint = !this.running ? "Запустите агента, чтобы написать ему"
      : this.blocked ? "Агент сейчас недоступен"
      : this.snapshot.ready !== true ? "Агент запускается…"
      : "Введите сообщение…";
    if (this.input.placeholder !== hint) this.input.placeholder = hint;
    this.updateModels();
    this.model.disabled = !enabled || this.snapshot.busy === true;
    this.manualModel.disabled = this.model.disabled;
    const modes = this.snapshot.modes ?? [];
    const modeOptions = JSON.stringify(modes);
    if (modeOptions !== this.modeOptions) {
      this.modeOptions = modeOptions;
      const inherited = this.el("option", "", "По умолчанию");
      inherited.value = "";
      inherited.disabled = true;
      this.mode.replaceChildren(inherited, ...modes.map((mode) => {
        const option = this.el("option", "", MODE_LABELS.get(mode) ?? mode);
        option.value = mode;
        return option;
      }));
    }
    const mode = this.modeDraft ?? this.snapshot.mode ?? "";
    this.mode.value = modes.includes(mode) ? mode : "";
    this.mode.disabled = this.sendButton.disabled || modes.length === 0;
    const selected = this.selectedModel() || this.snapshot.model || "";
    const catalog = this.snapshot.efforts ?? {};
    const levels = Object.hasOwn(catalog, selected) ? catalog[selected] ?? [] : catalog["*"] ?? [];
    const options = JSON.stringify(levels);
    if (options !== this.effortOptions) {
      this.effortOptions = options;
      const defaultOption = this.el("option", "", "По умолчанию");
      defaultOption.value = "";
      this.effort.replaceChildren(defaultOption, ...levels.map((level) => {
        const option = this.el("option", "", level);
        option.value = level;
        return option;
      }));
    }
    const applied = selected === this.snapshot.model || this.snapshot.efforts?.["*"]
      ? this.snapshot.effort : undefined;
    const effort = this.effortDraft ?? applied ?? "";
    this.effort.value = levels.includes(effort) ? effort : "";
    this.effort.disabled = this.sendButton.disabled || levels.length === 0;
    this.effort.title = levels.length ? "" : "Для этой модели уровни рассуждений недоступны";
    for (const button of Array.from(this.requests.querySelectorAll("button"))) button.disabled = !enabled;
  }

  /** The model to switch to with the next message; empty keeps the current one. */
  private selectedModel(): string {
    return this.model.value === MANUAL_MODEL ? this.manualModel.value.trim() : this.model.value;
  }

  private resetModel(): void {
    this.model.value = "";
    this.manualModel.value = "";
    this.manualModel.hidden = true;
  }

  /** Current model first, then what the CLI and the catalog offer, then a field for any name. */
  private updateModels(): void {
    const current = this.snapshot.model ?? "";
    // Once the agent reports the chosen model, the choice is simply the current one.
    if (!this.sent && current && this.selectedModel() === current) this.resetModel();
    // The CLI's own list; the effort table also names hidden models, so it only stands in.
    const offered = this.catalogModels.length ? this.catalogModels
      : Object.keys(this.snapshot.efforts ?? {}).filter((name) => name !== "*");
    const names = [...new Set(offered)].filter((name) => name && name !== current);
    const signature = JSON.stringify([current, names]);
    if (signature !== this.modelOptions) {
      this.modelOptions = signature;
      const chosen = this.model.value;
      const head = this.el("option", "", current ? `${current} (текущая)` : "По умолчанию CLI");
      head.value = "";
      const manual = this.el("option", "", "Другая…");
      manual.value = MANUAL_MODEL;
      this.model.replaceChildren(head, ...names.map((name) => {
        const option = this.el("option", "", name);
        option.value = name;
        return option;
      }), manual);
      this.model.value = chosen === MANUAL_MODEL || names.includes(chosen) ? chosen : "";
      this.manualModel.hidden = this.model.value !== MANUAL_MODEL;
    }
    const pending = this.selectedModel();
    this.modelNote.hidden = !pending || pending === current;
  }

  private tool(entry: DialogEntry): HTMLElement {
    const details = this.el("details", "agent-tool");
    details.dataset.entry = entry.id;
    details.open = this.expanded.has(entry.id);
    details.addEventListener("toggle", () => {
      if (details.open) this.expanded.add(entry.id);
      else this.expanded.delete(entry.id);
    });
    details.append(this.el("summary", "", `${toolLabel(entry)} · ${STATUS_LABELS.get(entry.status) ?? entry.status}`),
      this.el("pre", "", entry.text));
    if (entry.output) details.append(this.el("pre", "", entry.output));
    return details;
  }

  private renderRequests(pending: Readonly<Record<string, PendingRequest>>): void {
    // Reuse open forms while the rest of the transcript streams.
    const live = new Set(Object.keys(pending));
    for (const child of Array.from(this.requests.children)) {
      if (child instanceof HTMLElement && !live.has(child.dataset.request ?? "")) child.remove();
    }
    for (const [id, request] of Object.entries(pending)) {
      const existing = this.requests.querySelector<HTMLElement>(`[data-request="${CSS.escape(id)}"]`);
      const signature = JSON.stringify(request);
      if (existing && this.requestVersions.get(existing) === signature) continue;
      const focused = existing?.contains(this.element.ownerDocument.activeElement);
      const box = this.el("section", "agent-dialog-request");
      this.requestVersions.set(box, signature);
      box.dataset.request = id;
      box.append(this.el("strong", "", REQUEST_TITLES.get(request.title) ?? request.title));
      const gist = requestGist(request.payload);
      if (gist) box.append(this.el("pre", "", gist));
      const raw = this.el("details", "agent-dialog-request-raw");
      raw.append(this.el("summary", "", "Подробности"), this.el("pre", "", JSON.stringify(request.payload, null, 2)));
      box.append(raw);
      if (request.approval) {
        const deny = this.button("Отклонить", () => { this.send({ type: "answer", id, value: "deny" }); });
        deny.classList.add("agent-request-deny");
        box.append(deny, this.button("Разрешить", () => { this.send({ type: "answer", id, value: "allow" }); }));
      } else if (!this.questions(box, id, request)) {
        const input = this.el("textarea");
        input.placeholder = "Ответ (JSON для структурированного запроса)";
        box.append(input, this.button("Ответить", () => {
          let value: unknown = input.value;
          try { value = JSON.parse(input.value); } catch { /* text response */ }
          this.send({ type: "answer", id, value });
        }));
      }
      if (existing) existing.replaceWith(box);
      else this.requests.append(box);
      if (focused) {
        const safe = box.querySelector<HTMLElement>(".agent-request-deny") ?? box.querySelector<HTMLElement>("textarea, input, summary");
        safe?.focus();
      }
    }
    this.updateControls();
  }

  private questions(box: HTMLElement, id: string, request: PendingRequest): boolean {
    const payload = request.payload as { questions?: readonly { id?: string; question?: string; header?: string;
      options?: readonly { label: string; description?: string }[]; multiSelect?: boolean; isOther?: boolean }[] } | null;
    if (!payload || !Array.isArray(payload.questions) || !payload.questions.length) return false;
    const fields = payload.questions.map((question, index) => {
      const field = this.el("fieldset");
      field.append(this.el("legend", "", question.question ?? question.header ?? `Вопрос ${index + 1}`));
      const controls: HTMLInputElement[] = [];
      for (const option of question.options ?? []) {
        const label = this.el("label", "agent-question-option");
        const control = this.el("input");
        control.type = question.multiSelect ? "checkbox" : "radio";
        control.name = `${id}-${index}`;
        control.value = option.label;
        label.append(control, this.el("span", "", option.description ? `${option.label} · ${option.description}` : option.label));
        field.append(label);
        controls.push(control);
      }
      const other = this.el("input");
      other.placeholder = "Свой ответ";
      field.append(other);
      box.append(field);
      return { question, controls, other };
    });
    box.append(this.button("Ответить", () => {
      const answers: Record<string, unknown> = {};
      for (const { question, controls, other } of fields) {
        const chosen = controls.filter((control) => control.checked).map((control) => control.value);
        if (other.value.trim()) chosen.push(other.value.trim());
        if (!chosen.length) {
          this.showFault("Ответьте на все вопросы");
          return;
        }
        if (question.id) answers[question.id] = { answers: chosen };
        else if (question.question) answers[question.question] = chosen.join(", ");
      }
      this.showFault("");
      this.send({ type: "answer", id, value: answers });
    }));
    return true;
  }

  private markdown(node: HTMLElement, text: string): void {
    // Render code fences and headings as DOM text; CLI content never becomes HTML.
    const blocks = text.split(/(^```[^\n]*\n[\s\S]*?^```\s*$)/m);
    for (const block of blocks) {
      if (!block) continue;
      if (block.startsWith("```")) {
        node.append(this.el("pre", "agent-code", block.replace(/^```[^\n]*\n/, "").replace(/\n?```\s*$/, "")));
      } else this.prose(node, block);
    }
  }

  /** Paragraphs, headings and pipe tables, line by line: a heading needs no blank line after it. */
  private prose(node: HTMLElement, block: string): void {
    const lines = block.split("\n");
    let paragraph: string[] = [];
    const flush = (): void => {
      const value = paragraph.join("\n").replace(/^\n+|\n+$/g, "");
      paragraph = [];
      if (!value) return;
      const element = this.el("p");
      this.inline(element, value);
      node.append(element);
    };
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index] ?? "";
      const heading = /^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
      if (heading) {
        flush();
        const title = this.el("h4");
        this.inline(title, heading[2] ?? "");
        node.append(title);
      } else if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|[-:| ]+\|\s*$/.test(lines[index + 1] ?? "")) {
        flush();
        const table = this.el("table", "agent-dialog-table");
        const row = (value: string, cell: "th" | "td"): void => {
          const tr = this.el("tr");
          for (const part of value.trim().replace(/^\||\|$/g, "").split("|")) {
            const element = this.el(cell);
            this.inline(element, part.trim());
            tr.append(element);
          }
          table.append(tr);
        };
        row(line, "th");
        index += 1;
        while (/^\s*\|.*\|\s*$/.test(lines[index + 1] ?? "")) {
          index += 1;
          row(lines[index] ?? "", "td");
        }
        node.append(table);
      } else if (!line.trim()) flush();
      else paragraph.push(line);
    }
    flush();
  }

  private inline(node: HTMLElement, text: string): void {
    for (const value of text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/)) {
      if (value.startsWith("`") && value.endsWith("`")) node.append(this.el("code", "", value.slice(1, -1)));
      else if (value.startsWith("**") && value.endsWith("**")) node.append(this.el("strong", "", value.slice(2, -2)));
      else node.append(node.ownerDocument.createTextNode(value));
    }
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, name = "", text = ""): HTMLElementTagNameMap[K] {
    const value = this.element.ownerDocument.createElement(tag);
    value.className = name;
    value.textContent = text;
    return value;
  }

  private button(label: string, action: () => void): HTMLButtonElement {
    const button = this.el("button", "", label);
    button.type = "button";
    button.addEventListener("click", action);
    return button;
  }
}
