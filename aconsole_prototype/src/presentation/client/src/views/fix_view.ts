import type {
  FixChoice, FixDetail, FixItem, FixQueue, FixTarget,
} from "../contracts/finding_fix";
import type { FindingItem } from "../contracts/project_state";
import { clock, messageOf } from "../store/project_state_follower";
import type { JsonValue, WsClient } from "../transport/ws_client";

const PROFILE_KEY = "aconsole.fix.profile";
const MODEL_KEY = "aconsole.fix.model";
const POLL_MS = 2000;
const STATES: Readonly<Record<string, string>> = {
  queued: "в очереди", running: "выполняется", applied: "✓ исправлено", review: "на рассмотрении",
  failed: "не удалось", skipped: "пропущено", cancelled: "остановлено", discarded: "отклонено",
};
const QUEUE: Readonly<Record<string, string>> = {
  idle: "Очередь пуста", running: "Идут исправления", paused: "Пауза",
};
/** The stages of one fix, in order; ``safe`` is the extension's own fix, without tokens. */
const STAGES: readonly (readonly [string, string, string])[] = [
  ["check", "Проверка", "Замечание ещё есть в свежем отчёте анализатора"],
  ["safe", "Автоисправление", "Безопасное исправление самого расширения, без токенов"],
  ["copy", "Копия", "Копия проиндексированных файлов во временном каталоге"],
  ["model", "Модель", "Новая сессия CLI правит копию"],
  ["verify", "Перепроверка", "Анализатор проверяет копию: замечание ушло, новых ошибок нет"],
  ["apply", "Применение", "Изменение переносится в проект, если файлы там не менялись"],
];
const GUIDE = "Каждое исправление проходит этапы по очереди: " +
  STAGES.map(([, title, hint]) => `${title} — ${hint.toLowerCase()}`).join("; ") +
  ". «Автоисправление» идёт без модели; «Исправить моделью» пропускает автоисправление; " +
  "«Исправить выбранные» сначала пробует автоисправление, остальное отдаёт модели. " +
  "Изменение нескольких файлов ждёт «Применить». Очередь выполняет исправления по одному.";
const MODELS: Readonly<Record<string, readonly string[]>> = {
  claude: ["haiku", "sonnet", "opus"],
};

/** «Исправить»: the CLI and model of fixes, the queue, and the history of fixes. */
export class FixControls {
  readonly bar: HTMLElement;
  private readonly doc: Document;
  private readonly profile: HTMLSelectElement;
  private readonly model: HTMLInputElement;
  private readonly models: HTMLDataListElement;
  private readonly state: HTMLElement;
  private readonly controls: HTMLElement;
  private readonly progress: HTMLProgressElement;
  private queue: FixQueue | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private history: HTMLElement | null = null;

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    profiles: readonly string[], private readonly say: (text: string) => void,
    private readonly bulk: () => Promise<{ choice: FixChoice; total: number } | null>,
  ) {
    this.doc = doc;
    this.bar = this.el("div", "workspace-toolbar fix-bar");
    this.bar.setAttribute("role", "group");
    this.bar.setAttribute("aria-label", "Исправление замечаний");
    const pick = this.el("label");
    this.profile = this.el("select");
    for (const [value, title] of [["", "Только автоисправления"],
      ...profiles.map((id) => [id, id] as const)] as const) {
      const option = this.text("option", title);
      option.value = value;
      this.profile.append(option);
    }
    this.profile.value = profiles.includes(this.stored(PROFILE_KEY)) ? this.stored(PROFILE_KEY) : "";
    pick.append(this.doc.createTextNode("CLI"), this.profile);
    this.model = this.el("input");
    this.model.placeholder = "Модель (по умолчанию CLI)";
    this.model.setAttribute("aria-label", "Модель");
    this.model.value = this.stored(MODEL_KEY);
    this.models = this.el("datalist");
    this.models.id = `fix-models-${Math.random().toString(36).slice(2)}`;
    this.model.setAttribute("list", this.models.id);
    this.profile.addEventListener("change", () => { this.remember(); });
    this.model.addEventListener("change", () => { this.remember(); });
    this.state = this.el("span", "fix-state");
    this.state.setAttribute("role", "status");
    this.controls = this.el("span", "fix-controls");
    this.progress = this.el("progress", "fix-progress");
    this.progress.hidden = true;
    const guide = this.el("details", "fix-guide");
    guide.append(this.text("summary", "Как это работает"), this.text("p", GUIDE));
    const all = this.button("Исправить выбранные", () => { void this.fixChosen(); });
    all.title = "Все замечания текущего фильтра: сначала безопасные автоисправления, " +
      "остальные — моделью, каждое в новой сессии";
    this.bar.append(pick, this.model, this.models, all, this.progress, this.state, this.controls,
      guide);
    this.fillModels();
    void this.refresh();
  }

  dispose(): void {
    this.disposed = true;
    if (this.timer !== null) clearTimeout(this.timer);
  }

  /** Buttons of one finding row. */
  actions(item: FindingItem, fixes: boolean): HTMLElement[] {
    const target: FixTarget = {
      extension_id: item.extension_id, check_id: item.check_id, rule: item.rule,
      path: item.path, line: item.line, message: item.message, severity: item.severity,
    };
    const key = `${item.extension_id}/${item.rule}/${item.path}:${item.line}`;
    const found: HTMLElement[] = [];
    if (fixes) {
      const auto = this.button("Автоисправление", () => { void this.start([target], "auto"); });
      auto.dataset.key = `auto:${key}`;
      found.push(auto);
    }
    const model = this.button("Исправить моделью", () => { void this.start([target], "model"); });
    model.dataset.key = `model:${key}`;
    found.push(model);
    return found;
  }

  /** Show the history of fixes in ``host`` until another list takes it. */
  showHistory(host: HTMLElement | null): void {
    this.history = host;
    this.render();
  }

  async refresh(action = ""): Promise<void> {
    try {
      this.queue = await this.client.request("fix.queue", { action, limit: 200 }) as FixQueue;
      this.render();
    } catch (error) {
      if (!this.disposed) this.say(messageOf(error));
    }
    this.schedule();
  }

  private async fixChosen(): Promise<void> {
    let chosen: { choice: FixChoice; total: number } | null;
    try {
      chosen = await this.bulk();
    } catch (error) {
      this.say(messageOf(error));
      return;
    }
    if (chosen === null) {
      this.say("Выберите «Все замечания» или «С начала сессии».");
      return;
    }
    if (chosen.total === 0) {
      this.say("В текущем фильтре нет замечаний.");
      return;
    }
    const agent = this.profile.value ? `, остальные — ${this.profile.value}` : "";
    const ok = this.doc.defaultView?.confirm(`Исправить ${chosen.total} замечаний текущего ` +
      `фильтра? Сначала безопасные автоисправления${agent}. Каждое — в отдельной сессии.`);
    if (ok) await this.start([], "smart", chosen.choice, chosen.total);
  }

  private async start(findings: FixTarget[], method: string, choice?: FixChoice, total = 1): Promise<void> {
    if (method === "model" && !this.profile.value) {
      this.say("Выберите CLI для исправления моделью.");
      this.profile.focus();
      return;
    }
    try {
      const queue = await this.client.request("fix.start", {
        session_id: this.sessionId, findings: findings as unknown as JsonValue,
        choice: (choice ?? null) as unknown as JsonValue, method,
        profile_id: this.profile.value, model: this.model.value.trim(),
        limit: Math.min(2000, Math.max(1, total)),
      }) as FixQueue;
      this.queue = queue;
      this.say(queue.added ? `В очередь добавлено: ${queue.added}. Ход — в «Исправления».`
        : "Эти замечания уже в очереди.");
      this.render();
      this.schedule();
    } catch (error) {
      this.say(messageOf(error));
    }
  }

  private render(): void {
    const queue = this.queue;
    if (queue === null || this.disposed) return;
    const counts = queue.counts;
    const parts = [QUEUE[queue.state] ?? queue.state];
    const total = queue.batch_total ?? 0;
    const done = queue.batch_done ?? 0;
    this.progress.hidden = total === 0;
    this.progress.max = Math.max(1, total);
    this.progress.value = done;
    if (total) parts.push(`готово ${done} из ${total}`);
    const current = queue.items.find((item) => item.state === "running");
    if (current) {
      parts.push(`сейчас: ${current.target.rule} в ${current.target.path.split("/").pop()} — ` +
        `${current.step || "начинается"}${current.started_at_ms ? `, ${elapsed(current.started_at_ms)}` : ""}`);
    }
    for (const state of ["queued", "running", "applied", "review", "failed"]) {
      if (counts[state]) parts.push(`${STATES[state]} ${counts[state]}`);
    }
    this.state.textContent = parts.join(" · ");
    const buttons: HTMLElement[] = [];
    if (queue.state === "running") buttons.push(this.button("Пауза", () => { void this.refresh("pause"); }));
    if (queue.state === "paused") buttons.push(this.button("Продолжить", () => { void this.refresh("resume"); }));
    if (queue.state !== "idle") buttons.push(this.button("Остановить", () => { void this.refresh("stop"); }));
    if (counts["failed"] || counts["cancelled"]) {
      buttons.push(this.button("Повторить неудачные", () => { void this.refresh("retry"); }));
    }
    this.controls.replaceChildren(...buttons);
    if (this.history?.isConnected) {
      const open = new Set(Array.from(this.history.querySelectorAll<HTMLElement>("details[open]"),
        (node) => node.dataset.fix ?? ""));
      this.history.replaceChildren(...queue.items.map((item) => this.row(item, open.has(item.fix_id))));
      if (!queue.items.length) this.history.append(this.text("li", "Исправлений ещё не было."));
    }
  }

  private row(item: FixItem, open: boolean): HTMLElement {
    const row = this.el("li");
    row.dataset.state = item.state;
    const head = this.el("div", "diagnostics-head");
    const how = item.method === "auto" ? "автоисправление"
      : `${item.profile_id || "модель"}${item.model ? ` · ${item.model}` : ""}`;
    head.append(this.text("strong", STATES[item.state] ?? item.state),
      this.text("code", `${item.target.path}:${item.target.line}`),
      this.text("span", `${item.target.extension_id} · ${item.target.rule} · ${how}`));
    if (item.tokens_in || item.tokens_out) {
      head.append(this.text("span", `токены ${item.tokens_in}+${item.tokens_out}` +
        (item.tokens_cached ? ` (кэш ${item.tokens_cached})` : "") +
        (item.cost_usd ? ` · $${item.cost_usd.toFixed(3)}` : "")));
    }
    if (item.finished_at_ms) head.append(this.text("span", clock(item.finished_at_ms)));
    row.append(head, this.track(item), this.text("p", item.step || item.reason || item.target.message));
    if (item.state === "review") {
      row.append(this.button("Применить", () => { void this.decide("fix.apply", item.fix_id); }),
        this.button("Отклонить", () => { void this.decide("fix.discard", item.fix_id); }));
    }
    const files = item.files ?? [];
    if (files.length) {
      const details = this.el("details");
      details.dataset.fix = item.fix_id;
      const pre = this.el("pre", "diff-text");
      details.append(this.text("summary", `Изменения: ${files.join(", ")}`), pre);
      details.addEventListener("toggle", () => {
        if (details.open && !pre.textContent) void this.detail(item.fix_id, pre);
      });
      if (open) {
        details.open = true;
        void this.detail(item.fix_id, pre);
      }
      row.append(details);
    }
    return row;
  }

  /** The stages of the fix: passed, current (or where it stopped), still ahead. */
  private track(item: FixItem): HTMLElement {
    const list = this.el("ol", "fix-track");
    // «auto» never reaches a model; a model fix (also after a smart one found no safe fix)
    // shows its own path.
    const skipped = item.method === "auto" ? ["copy", "model"] : item.method === "model" ? ["safe"] : [];
    const stages = STAGES.filter(([id]) => !skipped.includes(id));
    const reached = stages.findIndex(([id]) => id === item.stage);
    const ended = !["queued", "running"].includes(item.state);
    stages.forEach(([id, title, hint], index) => {
      const step = this.text("li", title);
      step.title = hint;
      step.dataset.stage = id;
      let mark = reached < 0 ? "ahead" : index < reached ? "done" : index > reached ? "ahead" : "now";
      if (mark === "now" && ended) {
        mark = item.state === "applied" ? "done" : item.state === "review" ? "wait"
          : item.state === "skipped" ? "done" : "stop";
      }
      if (item.state === "skipped" && index > reached) mark = "skip";
      step.dataset.mark = mark;
      list.append(step);
    });
    const time = item.started_at_ms
      ? (item.finished_at_ms ? duration(item.finished_at_ms - item.started_at_ms)
        : elapsed(item.started_at_ms)) : "";
    if (time) list.append(this.text("li", time, "fix-time"));
    return list;
  }

  private async detail(fixId: string, host: HTMLElement): Promise<void> {
    try {
      const detail = await this.client.request("fix.detail", { fix_id: fixId }) as FixDetail;
      host.textContent = (detail.answer ? `${detail.answer}\n\n` : "") + (detail.diff || "Нет изменений.");
    } catch (error) {
      host.textContent = messageOf(error);
    }
  }

  private async decide(method: "fix.apply" | "fix.discard", fixId: string): Promise<void> {
    try {
      this.queue = await this.client.request(method, { fix_id: fixId }) as FixQueue;
      this.render();
    } catch (error) {
      this.say(messageOf(error));
    }
  }

  private schedule(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    const busy = this.queue !== null && this.queue.state !== "idle";
    if (this.disposed || !(busy || this.history?.isConnected)) return;
    this.timer = setTimeout(() => { void this.refresh(); }, POLL_MS);
  }

  private fillModels(): void {
    const kind = Object.keys(MODELS).find((name) => this.profile.value.toLowerCase().includes(name));
    this.models.replaceChildren(...(kind ? MODELS[kind] ?? [] : []).map((name) => {
      const option = this.el("option");
      option.value = name;
      return option;
    }));
  }

  private remember(): void {
    this.fillModels();
    try {
      this.doc.defaultView?.localStorage.setItem(PROFILE_KEY, this.profile.value);
      this.doc.defaultView?.localStorage.setItem(MODEL_KEY, this.model.value.trim());
    } catch { /* A private window keeps no choice. */ }
  }

  private stored(key: string): string {
    try {
      return this.doc.defaultView?.localStorage.getItem(key) ?? "";
    } catch {
      return "";
    }
  }

  private button(label: string, act: () => void): HTMLButtonElement {
    const button = this.text("button", label);
    button.type = "button";
    button.addEventListener("click", act);
    return button;
  }

  private text<K extends keyof HTMLElementTagNameMap>(tag: K, text: string, className?: string): HTMLElementTagNameMap[K] {
    const node = this.el(tag, className);
    node.textContent = text;
    return node;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}

function duration(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds} с` : `${Math.floor(seconds / 60)} мин ${seconds % 60} с`;
}

function elapsed(since: number): string {
  return `идёт ${duration(Date.now() - since)}`;
}
