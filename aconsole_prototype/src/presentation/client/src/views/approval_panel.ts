import type { ApprovalAnswer, ApprovalQueue, ApprovalRequest } from "../store/approval_queue";

const AGENT_NAMES: Readonly<Record<string, string>> = {
  claude: "Claude Code", codex: "Codex", opencode: "OpenCode",
};
export const LEVEL_NAMES: Readonly<Record<string, string>> = {
  low: "Низкий", medium: "Средний", high: "Высокий",
};

/**
 * The agent action that waits for a person, under the workspace.
 *
 * It takes its own row below the terminal, so it never covers the agent's
 * input line, and it never takes the focus by itself. One request is shown at
 * a time, starting with the oldest; the arrows walk through the rest.
 */
export class ApprovalPanel {
  private readonly doc: Document;
  private readonly element: HTMLElement;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly unsubscribe: () => void;
  private returnTo: HTMLElement | null = null;
  private current: string | null = null;
  /** What the panel was built from; a rebuild would drop what the person typed. */
  private built = "";
  private sending: string | null = null;
  private clock: HTMLElement | null = null;
  private position: HTMLElement | null = null;
  private alert: HTMLElement | null = null;

  constructor(
    host: HTMLElement,
    private readonly queue: ApprovalQueue,
    private readonly titleOf: (sessionId: string) => string | undefined,
    private readonly openSession: (sessionId: string) => void,
  ) {
    this.doc = host.ownerDocument;
    this.element = this.el("section", "approval-panel");
    this.element.setAttribute("aria-label", "Запрос разрешения агента");
    this.element.tabIndex = -1;
    this.element.setAttribute("aria-live", "polite");
    this.element.hidden = true;
    host.append(this.element);
    this.unsubscribe = queue.subscribe(() => { this.render(); });
    this.timer = setInterval(() => { this.tick(); }, 1000);
    this.render();
  }

  dispose(): void {
    clearInterval(this.timer);
    this.unsubscribe();
    this.element.remove();
  }

  /** Show the oldest request of a session; the person asked for it, so take the focus. */
  showSession(sessionId: string): void {
    const request = this.queue.requests.find((item) => item.session_id === sessionId);
    if (request === undefined) return;
    this.current = request.id;
    this.render();
    if (!this.element.contains(this.doc.activeElement) && this.doc.activeElement instanceof HTMLElement) {
      this.returnTo = this.doc.activeElement;
    }
    this.focusSafe();
  }

  private focusSafe(): void {
    (this.element.querySelector<HTMLElement>(".approval-deny:enabled") ?? this.element).focus({ preventScroll: true });
  }

  private render(): void {
    const requests = this.queue.requests;
    const request = requests.find((item) => item.id === this.current) ?? requests[0];
    if (request === undefined) {
      const focused = this.element.contains(this.doc.activeElement);
      this.element.hidden = true;
      this.element.replaceChildren();
      this.current = null;
      this.built = "";
      if (focused && this.returnTo?.isConnected) this.returnTo.focus({ preventScroll: true });
      this.returnTo = null;
      return;
    }
    this.current = request.id;
    const signature = JSON.stringify([request, this.titleOf(request.session_id), requests.length > 1]);
    if (signature !== this.built) {
      // A new policy reason or title rebuilds the same request: keep its error text.
      const note = this.element.dataset.id === request.id ? this.alert?.textContent ?? "" : "";
      const focused = this.element.contains(this.doc.activeElement);
      this.built = signature;
      this.build(request, requests.length > 1);
      if (note) this.fail(note);
      if (focused) this.focusSafe();
    }
    this.element.hidden = false;
    if (this.position !== null) {
      this.position.textContent = `${requests.indexOf(request) + 1} из ${requests.length}`;
    }
    this.tick();
  }

  private build(request: ApprovalRequest, several: boolean): void {
    this.element.dataset.id = request.id;
    this.element.dataset.level = request.level ?? "high";
    const head = this.el("header", "approval-panel-head");
    const who = this.el("button", "approval-panel-who");
    who.type = "button";
    who.textContent = this.titleOf(request.session_id) ?? "Сессия";
    who.title = "Открыть сессию";
    who.addEventListener("click", () => { this.openSession(request.session_id); });
    const agent = this.text("span", `${AGENT_NAMES[request.agent] ?? request.agent} · ${request.tool}`,
      "approval-panel-agent");
    const level = this.text("span", LEVEL_NAMES[request.level ?? "high"] ?? "", "approval-panel-level");
    level.title = "Критичность действия";
    this.clock = this.el("span", "approval-panel-timer");
    this.clock.title = "Осталось времени на ответ";
    // The panel is a live region; a countdown in it would be read out every second.
    this.clock.setAttribute("role", "timer");
    this.clock.setAttribute("aria-live", "off");
    head.append(who, agent, level, this.clock);
    this.position = null;
    if (several) head.append(this.walker());

    const summary = this.text("pre", request.summary, "approval-panel-summary");
    summary.tabIndex = 0;
    summary.setAttribute("aria-label", "Команда или путь");
    const reason = this.text("p", request.reason, "approval-panel-reason");
    reason.hidden = request.reason === "";
    this.alert = this.el("p", "approval-panel-error");
    this.alert.setAttribute("role", "alert");

    const remember = this.el("details", "approval-panel-remember");
    const scope = this.el("select");
    scope.setAttribute("aria-label", "Запомнить решение");
    for (const [value, label] of [["", "Только этот раз"], ["session", "Для этой сессии"],
      ["project", "Для этого проекта"], ["global", "Везде"]] as const) {
      const option = this.text("option", label);
      option.value = value;
      scope.append(option);
    }
    const pattern = this.el("input");
    pattern.value = request.suggestion;
    pattern.setAttribute("aria-label", "Шаблон правила");
    remember.append(this.text("summary", "Запомнить решение"), scope, pattern);

    const actions = this.el("div", "approval-panel-actions");
    const choices: [ApprovalAnswer["decision"], string][] = [["deny", "Отклонить"], ["allow", "Разрешить"]];
    if (request.native) choices.unshift(["native", "В терминал"]);
    for (const [decision, label] of choices) {
      const button = this.text("button", label, `approval-${decision}`);
      button.type = "button";
      button.disabled = this.sending === request.id;
      button.addEventListener("click", () => {
        void this.answer(request.id, {
          decision, remember: decision === "native" ? "" : scope.value, pattern: pattern.value,
        });
      });
      actions.append(button);
    }
    const foot = this.el("div", "approval-panel-foot");
    foot.append(remember, actions);
    const detail = this.el("details", "approval-panel-details");
    const data = this.text("pre", JSON.stringify(request, null, 2), "approval-panel-summary");
    data.tabIndex = 0;
    detail.append(this.text("summary", "Запрос целиком"), data);
    this.element.replaceChildren(head, summary, reason, detail, this.alert, foot);
  }

  private walker(): HTMLElement {
    const box = this.el("span", "approval-panel-walker");
    const step = (by: number): void => {
      const requests = this.queue.requests;
      const at = requests.findIndex((item) => item.id === this.current);
      this.current = requests[(at + by + requests.length) % requests.length]?.id ?? null;
      this.render();
    };
    this.position = this.el("span");
    const arrow = (label: string, sign: string, by: number): HTMLElement => {
      const button = this.text("button", sign);
      button.type = "button";
      button.setAttribute("aria-label", label);
      button.addEventListener("click", () => {
        step(by);
        this.element.querySelector<HTMLElement>(`[aria-label="${label}"]`)?.focus();
      });
      return button;
    };
    box.append(arrow("Предыдущий запрос", "‹", -1), this.position, arrow("Следующий запрос", "›", 1));
    return box;
  }

  private async answer(id: string, answer: ApprovalAnswer): Promise<void> {
    if (this.sending !== null) return;
    this.sending = id;
    this.enable(false);
    this.fail("");
    let problem = "";
    try {
      await this.queue.answer(id, answer);
    } catch (error) {
      problem = messageOf(error);
    }
    this.sending = null;
    this.enable(true);
    if (problem && this.current === id) this.fail(problem);
  }

  private enable(on: boolean): void {
    this.element.querySelectorAll<HTMLButtonElement>(".approval-panel-actions button")
      .forEach((button) => { button.disabled = !on; });
  }

  private fail(text: string): void {
    if (this.alert !== null) this.alert.textContent = text;
  }

  private tick(): void {
    const request = this.queue.requests.find((item) => item.id === this.current);
    if (request === undefined || this.clock === null) return;
    const left = Math.max(0, Math.round((request.expires_ms - Date.now()) / 1000));
    this.clock.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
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

function messageOf(error: unknown): string {
  return typeof error === "object" && error !== null && "message" in error &&
    typeof error.message === "string" ? error.message : "Не удалось отправить ответ";
}
