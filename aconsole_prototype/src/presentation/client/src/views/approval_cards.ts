import type { WsClient } from "../transport/ws_client";

/** One CLI request that waits for a person (``approval.pending``). */
export interface ApprovalCardData {
  readonly id: string;
  readonly agent: string;
  readonly session_id: string;
  readonly tool: string;
  readonly kind: string;
  readonly summary: string;
  readonly reason: string;
  readonly suggestion: string;
  readonly created_ms: number;
  readonly expires_ms: number;
}

const AGENT_NAMES: Readonly<Record<string, string>> = {
  claude: "Claude Code", codex: "Codex", opencode: "OpenCode",
};

function isCard(raw: unknown): raw is ApprovalCardData {
  if (typeof raw !== "object" || raw === null) return false;
  const value = raw as Record<string, unknown>;
  return typeof value["id"] === "string" && typeof value["summary"] === "string" &&
    typeof value["expires_ms"] === "number";
}

/**
 * Cards for agent actions that need a person, stacked over the workspace.
 *
 * The list is polled once a second. Allow and Deny answer the CLI directly;
 * "In terminal" hands the question back to the CLI's own prompt. "Remember"
 * also saves a rule, so the same action passes on its own next time.
 */
export class ApprovalCards {
  private readonly doc: Document;
  private readonly host: HTMLElement;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly unsubscribe: () => void;
  private readonly nodes = new Map<string, HTMLElement>();
  private busy = false;
  private disposed = false;

  constructor(
    root: HTMLElement,
    private readonly client: WsClient,
    private readonly titleOf: (sessionId: string) => string | undefined,
    private readonly openSession: (sessionId: string) => void,
  ) {
    this.doc = root.ownerDocument;
    this.host = this.doc.createElement("section");
    this.host.className = "approval-cards";
    this.host.setAttribute("aria-label", "Agent actions waiting for you");
    this.host.setAttribute("aria-live", "polite");
    root.append(this.host);
    this.unsubscribe = client.onState((state) => { if (state === "open") void this.refresh(); });
    this.timer = setInterval(() => { void this.refresh(); this.tick(); }, 1000);
  }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    this.unsubscribe();
    this.host.remove();
  }

  private async refresh(): Promise<void> {
    if (this.busy || this.disposed || this.client.state !== "open") return;
    this.busy = true;
    try {
      const raw = await this.client.request("approval.pending", {});
      const cards = Array.isArray(raw) ? raw.filter(isCard) : [];
      this.render(cards);
    } catch {
      // The next poll retries; a closed socket shows in the sidebar status.
    } finally {
      this.busy = false;
    }
  }

  private render(cards: readonly ApprovalCardData[]): void {
    const live = new Set(cards.map((card) => card.id));
    for (const [id, node] of this.nodes) {
      if (!live.has(id)) {
        node.remove();
        this.nodes.delete(id);
      }
    }
    for (const card of cards) {
      if (!this.nodes.has(card.id)) {
        const node = this.build(card);
        this.nodes.set(card.id, node);
        this.host.append(node);
      }
    }
    this.host.hidden = this.nodes.size === 0;
    this.tick();
  }

  private build(card: ApprovalCardData): HTMLElement {
    const node = this.el("article", "approval-card");
    node.dataset.id = card.id;
    node.dataset.expires = String(card.expires_ms);
    const head = this.el("header", "approval-card-head");
    const who = this.el("button", "approval-card-who");
    who.type = "button";
    who.textContent = `${AGENT_NAMES[card.agent] ?? card.agent} · ${this.titleOf(card.session_id) ?? "session"}`;
    who.title = "Open this session";
    who.addEventListener("click", () => { this.openSession(card.session_id); });
    const timer = this.el("span", "approval-card-timer");
    head.append(who, timer);

    const what = this.el("p", "approval-card-tool");
    what.textContent = `${card.tool} · ${card.kind}`;
    const summary = this.el("pre", "approval-card-summary");
    summary.textContent = card.summary;
    const reason = this.el("p", "approval-card-reason");
    reason.textContent = card.reason;
    reason.hidden = card.reason === "";

    const remember = this.el("div", "approval-card-remember");
    const scope = this.el("select");
    scope.setAttribute("aria-label", "Remember this decision");
    for (const [value, label] of [["", "Just this once"], ["session", "Remember for this session"],
      ["project", "Remember for this project"], ["global", "Remember everywhere"]] as const) {
      const option = this.el("option");
      option.value = value;
      option.textContent = label;
      scope.append(option);
    }
    const pattern = this.el("input");
    pattern.value = card.suggestion;
    pattern.setAttribute("aria-label", "Rule pattern");
    pattern.hidden = true;
    scope.addEventListener("change", () => { pattern.hidden = scope.value === ""; });
    remember.append(scope, pattern);

    const actions = this.el("div", "approval-card-actions");
    const answer = (decision: string): void => {
      actions.querySelectorAll("button").forEach((button) => { button.disabled = true; });
      void this.client.request("approval.answer", {
        approval_id: card.id, decision, remember: decision === "native" ? "" : scope.value,
        pattern: pattern.value,
      }).then(() => this.refresh(), () => this.refresh());
    };
    for (const [decision, label] of [["native", "In terminal"], ["deny", "Deny"],
      ["allow", "Allow"]] as const) {
      const button = this.el("button", `approval-${decision}`);
      button.type = "button";
      button.textContent = label;
      button.addEventListener("click", () => { answer(decision); });
      actions.append(button);
    }
    node.append(head, what, summary, reason, remember, actions);
    return node;
  }

  private tick(): void {
    const now = Date.now();
    for (const node of this.nodes.values()) {
      const left = Math.max(0, Math.round((Number(node.dataset.expires) - now) / 1000));
      const timer = node.querySelector(".approval-card-timer");
      if (timer) timer.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    }
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}
