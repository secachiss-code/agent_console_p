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
  readonly context?: number | null;
  readonly entries?: readonly DialogEntry[];
  readonly pending?: Readonly<Record<string, PendingRequest>>;
  readonly busy?: boolean;
  readonly ready?: boolean;
  readonly error?: string;
}

type Send = (command: Record<string, unknown>) => boolean;

export class AgentDialogView {
  readonly element: HTMLElement;
  private readonly transcript: HTMLElement;
  private readonly activity: HTMLElement;
  private readonly requests: HTMLElement;
  private readonly fault: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly model: HTMLInputElement;
  private readonly sendButton: HTMLButtonElement;
  private readonly interruptButton: HTMLButtonElement;
  private readonly expanded = new Set<string>();
  private snapshot: DialogSnapshot = {};
  private fingerprint = "";
  private running = false;
  private blocked = false;
  private sent = "";

  constructor(host: HTMLElement, private readonly send: Send) {
    const doc = host.ownerDocument;
    this.element = doc.createElement("section");
    this.element.className = "agent-dialog";
    this.element.hidden = true;
    this.transcript = this.el("div", "agent-dialog-transcript");
    this.transcript.setAttribute("role", "log");
    this.activity = this.el("div", "agent-dialog-activity");
    this.requests = this.el("div", "agent-dialog-requests");
    this.fault = this.el("div", "agent-dialog-fault");
    this.fault.setAttribute("role", "status");
    const composer = this.el("form", "agent-dialog-composer");
    this.input = this.el("textarea");
    this.input.placeholder = "Введите сообщение…";
    this.input.setAttribute("aria-label", "Сообщение агенту");
    this.input.rows = 3;
    const controls = this.el("div", "agent-dialog-controls");
    this.model = this.el("input");
    this.model.placeholder = "Модель CLI по умолчанию";
    this.model.setAttribute("aria-label", "Модель агента");
    this.sendButton = this.button("Отправить", () => this.submit());
    this.interruptButton = this.button("Прервать", () => { this.send({ type: "interrupt" }); });
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        this.submit();
      }
    });
    composer.addEventListener("submit", (event) => { event.preventDefault(); this.submit(); });
    controls.append(this.model, this.interruptButton, this.sendButton);
    composer.append(this.input, controls);
    this.element.append(this.transcript, this.activity, this.requests, this.fault, composer);
    host.append(this.element);
    this.updateControls();
  }

  setModels(names: readonly string[]): void {
    const list = this.el("datalist");
    list.id = `agent-models-${crypto.randomUUID()}`;
    for (const name of names) {
      const option = this.el("option");
      option.value = name;
      list.append(option);
    }
    this.element.querySelector("datalist")?.remove();
    this.element.append(list);
    this.model.setAttribute("list", list.id);
  }

  setState(running: boolean, blocked: boolean): void {
    this.running = running;
    this.blocked = blocked;
    if (!running) this.sent = "";
    this.updateControls();
  }

  render(snapshot: DialogSnapshot): void {
    if (this.snapshot.provider_id !== snapshot.provider_id) this.model.value = "";
    this.snapshot = snapshot;
    if (this.sent && snapshot.entries?.some((entry) => entry.id === this.sent)) this.sent = "";
    this.updateControls();
    const fingerprint = JSON.stringify(snapshot);
    if (fingerprint === this.fingerprint) return;
    this.fingerprint = fingerprint;
    const atEnd = this.transcript.scrollHeight - this.transcript.scrollTop - this.transcript.clientHeight < 60;
    const entries = snapshot.entries ?? [];
    const nodes: HTMLElement[] = [];
    if (snapshot.truncated) nodes.push(this.el("p", "agent-dialog-note", "Показана последняя часть истории диалога."));
    let group: DialogEntry[] = [];
    const flushTools = (): void => {
      if (!group.length) return;
      const calls = this.el("details", "agent-tool-group");
      const key = `group:${group[0]?.id ?? ""}`;
      calls.open = this.expanded.has(key) || group.some((entry) => this.expanded.has(entry.id));
      calls.addEventListener("toggle", () => { if (calls.open) this.expanded.add(key); else this.expanded.delete(key); });
      calls.append(this.el("summary", "", `Действия инструментов · ${group.length}`), ...group.map((entry) => this.tool(entry)));
      nodes.push(calls);
      group = [];
    };
    for (const entry of entries) {
      if (entry.kind === "tool") {
        // Active calls stay in the activity strip until explicitly opened here.
        if (entry.status === "running" && !this.expanded.has(entry.id)) continue;
        group.push(entry);
      } else {
        flushTools();
        const node = this.el("article", `agent-message agent-message-${entry.kind}`);
        node.append(this.el("strong", "", entry.kind === "user" ? "Вы" : "Агент"));
        this.markdown(node, entry.text);
        nodes.push(node);
      }
    }
    flushTools();
    this.transcript.replaceChildren(...nodes);
    if (atEnd) this.transcript.scrollTop = this.transcript.scrollHeight;
    const active = entries.filter((entry) => entry.kind === "tool" && entry.status === "running");
    this.activity.replaceChildren();
    for (const entry of active) {
      this.activity.append(this.button(`◉ ${entry.name} · ${entry.text.slice(0, 90)} ▸`, () => {
        this.expanded.add(entry.id);
        this.fingerprint = "";
        this.render(snapshot);
        this.transcript.querySelector(`[data-entry="${CSS.escape(entry.id)}"]`)?.scrollIntoView({ block: "nearest" });
      }));
    }
    if (snapshot.busy && !active.length) this.activity.append(this.el("span", "", "● Агент работает"));
    this.renderRequests(snapshot.pending ?? {});
    this.fault.textContent = snapshot.error ?? "";
    this.model.placeholder = snapshot.model || "Модель CLI по умолчанию";
  }

  focus(): void { this.input.focus(); }

  private submit(): void {
    const value = this.input.value.trim();
    if (!value || this.sendButton.disabled) return;
    const id = crypto.randomUUID();
    if (this.send({ type: "prompt", id, text: value, model: this.model.value.trim() })) {
      this.sent = id;
      this.input.value = "";
      this.updateControls();
    } else this.fault.textContent = "Не удалось отправить сообщение";
  }

  private updateControls(): void {
    const enabled = this.running && !this.blocked && this.snapshot.ready === true;
    this.sendButton.disabled = !enabled || this.snapshot.busy === true || Boolean(this.sent);
    this.interruptButton.disabled = !enabled || this.snapshot.busy !== true;
    this.input.disabled = !enabled;
    this.model.disabled = !enabled || this.snapshot.busy === true;
    for (const button of Array.from(this.requests.querySelectorAll("button"))) button.disabled = !enabled;
  }

  private tool(entry: DialogEntry): HTMLElement {
    const details = this.el("details", "agent-tool");
    details.dataset.entry = entry.id;
    details.open = this.expanded.has(entry.id);
    details.addEventListener("toggle", () => {
      if (details.open) this.expanded.add(entry.id);
      else this.expanded.delete(entry.id);
    });
    details.append(this.el("summary", "", `${entry.name || "Инструмент"} · ${entry.status === "running" ? "в работе" : entry.status === "completed" ? "готово" : entry.status}`),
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
      if (this.requests.querySelector(`[data-request="${CSS.escape(id)}"]`)) continue;
      const box = this.el("section", "agent-dialog-request");
      box.dataset.request = id;
      box.append(this.el("strong", "", request.title), this.el("pre", "", JSON.stringify(request.payload, null, 2)));
      if (request.approval) {
        box.append(this.button("Разрешить", () => { this.send({ type: "answer", id, value: "allow" }); }),
          this.button("Отклонить", () => { this.send({ type: "answer", id, value: "deny" }); }));
      } else if (!this.questions(box, id, request)) {
        const input = this.el("textarea");
        input.placeholder = "Ответ (JSON для структурированного запроса)";
        box.append(input, this.button("Ответить", () => {
          let value: unknown = input.value;
          try { value = JSON.parse(input.value); } catch { /* text response */ }
          this.send({ type: "answer", id, value });
        }));
      }
      this.requests.append(box);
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
        if (!chosen.length) return;
        if (question.id) answers[question.id] = { answers: chosen };
        else if (question.question) answers[question.question] = chosen.join(", ");
      }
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
      } else {
        for (const line of block.split(/\n\n/)) {
          const heading = /^(#{1,6})\s+(.+)$/.exec(line);
          if (heading) { const title = this.el("h4"); this.inline(title, heading[2] ?? ""); node.append(title); }
          else if (/^\|.*\|\s*\n\|[-: |]+\|/m.test(line)) {
            const table = this.el("table", "agent-dialog-table");
            const lines = line.split("\n");
            for (const [index, row] of lines.entries()) {
              if (index === 1) continue;
              const tr = this.el("tr");
              for (const value of row.trim().replace(/^\||\|$/g, "").split("|")) {
                const cell = index === 0 ? this.el("th") : this.el("td");
                this.inline(cell, value.trim()); tr.append(cell);
              }
              table.append(tr);
            }
            node.append(table);
          } else { const paragraph = this.el("p"); this.inline(paragraph, line); node.append(paragraph); }
        }
      }
    }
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
