/**
 * Protected approval card.
 *
 * The overlay is a separate, non-resizing layer: showing it never moves focus
 * into the dialog, never blurs xterm, and never changes the terminal geometry.
 * A dangerous Allow stays disabled for 500 ms of the monotonic clock. Each
 * pointer/click handler is bound to the approval id and nonce that were current
 * when the card was rendered, so a card replaced under the pointer cannot send
 * a decision for the new card (or the old one).
 *
 * The terminal itself remains the keyboard owner while the card is visible.
 * Enter/Space on an action button is accepted only through the same gate as a
 * pointer click; when the card is settled, focus is returned to the terminal.
 */

export const APPROVAL_ARM_DELAY_MS = 500;
export const DANGEROUS_ALLOW_DELAY_MS = APPROVAL_ARM_DELAY_MS;
export const APPROVAL_HOLD_MS = 540_000;

export type ApprovalDecision = "allow" | "deny";
export type ApprovalResolution = ApprovalDecision | "release";

export type ApprovalDecideSink = (
  decision: ApprovalDecision,
  nonce: string,
  rememberForTab: boolean,
  card: ApprovalCard,
) => unknown;

export type ApprovalReleaseSink = (
  nonce: string,
  card: ApprovalCard,
) => unknown;

/**
 * One pending approval as delivered by the daemon.
 *
 * Both camelCase and snake_case names are accepted because snapshots and
 * synthetic test fixtures use both spellings. The nonce is the only mandatory
 * field; the id falls back to the nonce when the daemon omits it.
 */
export interface ApprovalCard {
  readonly approvalId?: string;
  readonly approval_id?: string;
  readonly id?: string;
  readonly nonce?: string;
  readonly approvalNonce?: string;
  readonly approval_nonce?: string;
  readonly token?: string;
  readonly toolName?: string;
  readonly tool_name?: string;
  readonly title?: string;
  readonly commandSummary?: string;
  readonly command_summary?: string;
  readonly summary?: string;
  readonly command?: string;
  readonly riskTags?: readonly string[] | string;
  readonly risk_tags?: readonly string[] | string;
  readonly risks?: readonly string[] | string;
  readonly dangerous?: boolean;
  readonly risky?: boolean;
  readonly requiresHold?: boolean;
  readonly requires_hold?: boolean;
  readonly expired?: boolean;
  readonly expiresAtEpochMs?: number;
  readonly expires_at_epoch_ms?: number;
  readonly expiresAt?: number;
  readonly expires_at?: number;
  readonly deadlineEpochMs?: number;
  readonly deadline_epoch_ms?: number;
  readonly sessionId?: string;
  readonly session_id?: string;
  readonly activeRulesCount?: number;
  readonly active_rules_count?: number;
  readonly rememberForTab?: boolean;
  readonly remember_for_tab?: boolean;
  readonly onDecide?: ApprovalDecideSink;
  readonly onDecision?: ApprovalDecideSink;
  readonly decide?: ApprovalDecideSink;
  readonly onRelease?: ApprovalReleaseSink;
  readonly release?: ApprovalReleaseSink;
}

export interface FocusGeometry {
  readonly cols: number;
  readonly rows: number;
}

/**
 * The part of xterm (or a test double) the overlay needs.
 *
 * `focus` is deliberately optional so a bare DOM element and a real xterm
 * instance both fit. Geometry is only read; the overlay never publishes a
 * resize. `isFocused` is optional and is not used to steal focus on show.
 */
export interface FocusHandle {
  readonly element?: Element | null;
  readonly cols?: number;
  readonly rows?: number;
  readonly geometry?: FocusGeometry | (() => FocusGeometry | null) | null;
  focus?(options?: FocusOptions): void;
  blur?(options?: FocusOptions): void;
  isFocused?(): boolean;
  restore?(): void;
}

export interface ApprovalDecideParams {
  readonly approval_id: string;
  readonly decision: ApprovalDecision;
  readonly nonce: string;
  readonly remember_for_tab?: boolean;
}

export interface ApprovalReleaseParams {
  readonly approval_id: string;
  readonly nonce: string;
}

export interface ApprovalRpc {
  request(method: string, params: Readonly<Record<string, unknown>>): Promise<unknown>;
}

export type ApprovalRequest = (
  method: string,
  params: Readonly<Record<string, unknown>>,
) => unknown;

export interface ApprovalClock {
  now?(): number;
  nowMs?(): number;
  monotonic?(): number;
}

export interface ApprovalOverlayOptions {
  readonly root?: HTMLElement | null;
  readonly document?: Document | null;
  readonly rpc?: unknown;
  readonly now?: () => number;
  readonly wallNow?: () => number;
  readonly clock?: ApprovalClock | (() => number);
  readonly setTimeout?: (handler: () => void, delayMs: number) => unknown;
  readonly clearTimeout?: (handle: unknown) => void;
  readonly armDelayMs?: number;
  readonly onDecide?: ApprovalDecideSink;
  readonly onRelease?: ApprovalReleaseSink;
  readonly activeRulesCount?: number;
}

export interface NormalizedApprovalCard {
  readonly id: string;
  readonly nonce: string;
  readonly toolName: string;
  readonly commandSummary: string;
  readonly riskTags: readonly string[];
  readonly dangerous: boolean;
  readonly expired: boolean;
  readonly expiresAtEpochMs: number | null;
  readonly activeRulesCount: number;
  readonly rememberForTab: boolean;
  readonly source: ApprovalCard;
}

interface CardToken {
  readonly id: string;
  readonly nonce: string;
}

interface PointerGesture {
  readonly decision: ApprovalResolution;
  readonly token: CardToken;
}

type TimerHandle = unknown;
type TimerSetter = (handler: () => void, delayMs: number) => TimerHandle;
type TimerClearer = (handle: TimerHandle) => void;

/**
 * A card id and the id that armed it are armed only while they match, the
 * monotonic hold has elapsed, and the card has not expired.
 */
export function allowIsArmed(
  cardId: string | null | undefined,
  armedCardId: string | null | undefined,
  elapsedMs: number,
  expired: boolean,
): boolean {
  return (
    !expired &&
    typeof cardId === "string" &&
    cardId.length > 0 &&
    cardId === armedCardId &&
    Number.isFinite(elapsedMs) &&
    elapsedMs >= APPROVAL_ARM_DELAY_MS
  );
}

export function normalizeApprovalCard(
  card: ApprovalCard,
): NormalizedApprovalCard {
  if (typeof card !== "object" || card === null) {
    throw new TypeError("ApprovalCard must be an object");
  }
  const nonce = firstText(
    card.nonce,
    card.approvalNonce,
    card.approval_nonce,
    card.token,
  );
  if (nonce === null) {
    throw new TypeError("ApprovalCard requires a non-empty nonce");
  }
  const id =
    firstText(card.approvalId, card.approval_id, card.id) ?? nonce;
  const riskTags = stringList(
    card.riskTags ?? card.risk_tags ?? card.risks,
  );
  return {
    id,
    nonce,
    toolName:
      firstText(card.toolName, card.tool_name, card.title) ?? "Approval",
    commandSummary:
      firstText(card.commandSummary, card.command_summary, card.summary, card.command) ??
      "",
    riskTags,
    dangerous:
      card.dangerous === true ||
      card.risky === true ||
      card.requiresHold === true ||
      card.requires_hold === true ||
      riskTags.length > 0,
    expired: card.expired === true,
    expiresAtEpochMs: firstNumber(
      card.expiresAtEpochMs,
      card.expires_at_epoch_ms,
      card.expiresAt,
      card.expires_at,
      card.deadlineEpochMs,
      card.deadline_epoch_ms,
    ),
    activeRulesCount: nonNegativeInteger(
      card.activeRulesCount ?? card.active_rules_count,
    ),
    rememberForTab:
      card.rememberForTab === true || card.remember_for_tab === true,
    source: card,
  };
}

/** Interactive overlay bound to one root element and optional transport. */
export class ApprovalOverlay {
  private readonly rootValue: HTMLElement | null;

  private readonly documentValue: Document | null;

  private readonly rpcValue: unknown;

  private readonly nowValue: () => number;

  private readonly wallNowValue: () => number;

  private readonly setTimerValue: TimerSetter;

  private readonly clearTimerValue: TimerClearer;

  private readonly armDelayValue: number;

  private readonly decideSinkValue: ApprovalDecideSink | null;

  private readonly releaseSinkValue: ApprovalReleaseSink | null;

  private readonly configuredRulesCount: number;

  private cardValue: NormalizedApprovalCard | null = null;

  private focusValue: FocusHandle | null = null;

  private geometryValue: FocusGeometry | null = null;

  private shownAtValue = 0;

  private armedCardIdValue: string | null = null;

  private rememberValue = false;

  private submittingValue = false;

  private errorValue: unknown = null;

  private elementValue: HTMLElement | null = null;

  private mountedRootValue: HTMLElement | null = null;

  private allowButtonValue: HTMLButtonElement | null = null;

  private denyButtonValue: HTMLButtonElement | null = null;

  private releaseButtonValue: HTMLButtonElement | null = null;

  private rememberInputValue: HTMLInputElement | null = null;

  private ttlValue: HTMLElement | null = null;

  private armTimer: TimerHandle = null;

  private expiryTimer: TimerHandle = null;

  private gesture: PointerGesture | null = null;

  constructor(options?: ApprovalOverlayOptions);
  constructor(root: HTMLElement | null, options?: ApprovalOverlayOptions);
  constructor(
    rpc: ApprovalRpc | ApprovalRequest,
    options?: ApprovalOverlayOptions,
  );
  constructor(
    first?:
      | ApprovalOverlayOptions
      | HTMLElement
      | ApprovalRpc
      | ApprovalRequest
      | null,
    second?:
      | ApprovalOverlayOptions
      | HTMLElement
      | ApprovalRpc
      | ApprovalRequest
      | null,
    third?: ApprovalOverlayOptions,
  ) {
    let options: ApprovalOverlayOptions = {};
    let root: HTMLElement | null | undefined;
    let rpc: unknown;
    for (const candidate of [first, second, third]) {
      if (candidate === undefined || candidate === null) {
        continue;
      }
      if (isDomNode(candidate)) {
        root = candidate as HTMLElement;
      } else if (isRpc(candidate)) {
        rpc = candidate;
      } else if (isOptions(candidate)) {
        options = { ...options, ...candidate };
      }
    }
    this.rootValue = root ?? options.root ?? null;
    this.documentValue = options.document ?? null;
    this.rpcValue = rpc ?? options.rpc;
    this.nowValue = resolveMonotonic(options);
    this.wallNowValue =
      options.wallNow ??
      (() =>
        typeof Date.now === "function" ? Date.now() : 0);
    this.setTimerValue =
      options.setTimeout ?? defaultSetTimeout;
    this.clearTimerValue =
      options.clearTimeout ?? defaultClearTimeout;
    this.armDelayValue =
      finiteNonNegative(options.armDelayMs) ?? APPROVAL_ARM_DELAY_MS;
    this.decideSinkValue = options.onDecide ?? null;
    this.releaseSinkValue = options.onRelease ?? null;
    this.configuredRulesCount = nonNegativeInteger(
      options.activeRulesCount,
    );
  }

  /** Root this view is bound to, or null when it resolves one lazily. */
  get boundRoot(): HTMLElement | null {
    return this.rootValue;
  }

  get currentCard(): ApprovalCard | null {
    return this.cardValue?.source ?? null;
  }

  get cardId(): string | null {
    return this.cardValue?.id ?? null;
  }

  get nonce(): string | null {
    return this.cardValue?.nonce ?? null;
  }

  get armedCardId(): string | null {
    return this.armedCardIdValue;
  }

  get shownAt(): number | null {
    return this.cardValue === null ? null : this.shownAtValue;
  }

  get overlayElement(): HTMLElement | null {
    return this.elementValue;
  }

  get allowButton(): HTMLButtonElement | null {
    return this.allowButtonValue;
  }

  get denyButton(): HTMLButtonElement | null {
    return this.denyButtonValue;
  }

  get releaseButton(): HTMLButtonElement | null {
    return this.releaseButtonValue;
  }

  get terminalGeometry(): FocusGeometry | null {
    return this.geometryValue;
  }

  get lastError(): unknown {
    return this.errorValue;
  }

  get isExpired(): boolean {
    return this.cardValue === null || this.expiredNow(this.cardValue);
  }

  /**
   * Show one card without taking focus or changing terminal geometry.
   *
   * Showing a different card cancels the previous arm/expiry timers and
   * re-renders the actions. The pointer gesture is intentionally kept: if the
   * previous card changed while the pointer was down, the following click is
   * rejected even if it is delivered to the replacement button.
   */
  showApproval(card: ApprovalCard, focus: FocusHandle): void {
    const normalized = normalizeApprovalCard(card);
    this.clearArmTimer();
    this.clearExpiryTimer();
    this.cardValue = normalized;
    this.focusValue = focus;
    this.geometryValue = readGeometry(focus);
    this.shownAtValue = clockValue(this.nowValue);
    this.armedCardIdValue = normalized.id;
    this.rememberValue = normalized.rememberForTab;
    this.submittingValue = false;
    this.errorValue = null;
    this.render(normalized);
    this.updateButtons();
    this.scheduleArm(normalized);
    this.scheduleExpiry(normalized);
  }

  /** Recompute disabled states from the current monotonic/wall clocks. */
  refresh(): void {
    this.updateButtons();
  }

  /** Programmatic Allow through the same 500 ms gate as the button. */
  allow(rememberForTab = this.rememberValue): void {
    this.attemptCurrent("allow", rememberForTab);
  }

  /** Programmatic Deny; no arm delay is applied to a refusal. */
  deny(rememberForTab = this.rememberValue): void {
    this.attemptCurrent("deny", rememberForTab);
  }

  /** Programmatic release back to the native terminal. */
  releaseToNative(): void {
    this.attemptCurrent("release", false);
  }

  /** Alias used by callers that name the decision explicitly. */
  decide(decision: ApprovalDecision, rememberForTab = this.rememberValue): void {
    this.attemptCurrent(decision, rememberForTab);
  }

  /** Remove the card and return keyboard focus to the terminal handle. */
  hide(): void {
    const focus = this.focusValue;
    this.clearArmTimer();
    this.clearExpiryTimer();
    this.removeMountedElement();
    this.elementValue = null;
    this.mountedRootValue = null;
    this.allowButtonValue = null;
    this.denyButtonValue = null;
    this.releaseButtonValue = null;
    this.rememberInputValue = null;
    this.ttlValue = null;
    this.cardValue = null;
    this.focusValue = null;
    this.geometryValue = null;
    this.submittingValue = false;
    this.gesture = null;
    if (focus !== null) {
      restoreFocus(focus);
    }
  }

  /** Aliases used by the shell and by tests. */
  close(): void {
    this.hide();
  }

  dismiss(): void {
    this.hide();
  }

  destroy(): void {
    this.hide();
  }

  private attemptCurrent(
    decision: ApprovalResolution,
    rememberForTab: boolean,
  ): void {
    const card = this.cardValue;
    if (card === null) {
      return;
    }
    this.attempt(decision, tokenOf(card), rememberForTab);
  }

  private attempt(
    decision: ApprovalResolution,
    token: CardToken,
    rememberForTab: boolean,
  ): void {
    const card = this.cardValue;
    if (card === null || !sameCard(card, token) || this.submittingValue) {
      return;
    }
    this.updateButtons();
    const now = clockValue(this.nowValue);
    const expired = this.expiredNow(card);
    if (expired) {
      return;
    }
    if (
      decision === "allow" &&
      !allowIsArmed(
        card.id,
        this.armedCardIdValue,
        now - this.shownAtValue,
        expired,
      )
    ) {
      return;
    }

    this.submittingValue = true;
    const source = card.source;
    this.hide();
    try {
      const outcome =
        decision === "release"
          ? this.invokeRelease(card)
          : this.invokeDecision(decision, card, source, rememberForTab);
      if (isPromiseLike(outcome)) {
        void Promise.resolve(outcome).catch((error: unknown) => {
          this.errorValue = error;
        });
      }
    } catch (error) {
      this.errorValue = error;
    }
  }

  private invokeDecision(
    decision: ApprovalDecision,
    card: NormalizedApprovalCard,
    source: ApprovalCard,
    rememberForTab: boolean,
  ): unknown {
    const sink =
      this.decideSinkValue ??
      source.onDecide ??
      source.onDecision ??
      source.decide;
    if (sink !== undefined) {
      return sink(decision, card.nonce, rememberForTab, source);
    }
    const params: ApprovalDecideParams =
      rememberForTab
        ? {
            approval_id: card.id,
            decision,
            nonce: card.nonce,
            remember_for_tab: true,
          }
        : {
            approval_id: card.id,
            decision,
            nonce: card.nonce,
          };
    return this.sendRpc("approval.decide", params);
  }

  private invokeRelease(card: NormalizedApprovalCard): unknown {
    const source = card.source;
    const sink = this.releaseSinkValue ?? source.onRelease ?? source.release;
    if (sink !== undefined) {
      return sink(card.nonce, source);
    }
    const params: ApprovalReleaseParams = {
      approval_id: card.id,
      nonce: card.nonce,
    };
    return this.sendRpc("approval.release", params);
  }

  private sendRpc(method: string, params: object): unknown {
    const record = params as Readonly<Record<string, unknown>>;
    const rpc = this.rpcValue;
    if (typeof rpc === "function") {
      return (rpc as ApprovalRequest)(method, record);
    }
    if (isRecord(rpc) && typeof rpc["request"] === "function") {
      return (rpc["request"] as ApprovalRequest).call(rpc, method, record);
    }
    return undefined;
  }

  private scheduleArm(card: NormalizedApprovalCard): void {
    const token = tokenOf(card);
    const elapsed = Math.max(
      0,
      clockValue(this.nowValue) - this.shownAtValue,
    );
    const delay = Math.max(0, this.armDelayValue - elapsed);
    this.armTimer = this.setTimerValue(() => {
      if (!this.isCurrent(token)) {
        return;
      }
      this.armTimer = null;
      this.updateButtons();
    }, delay);
  }

  private scheduleExpiry(card: NormalizedApprovalCard): void {
    if (card.expiresAtEpochMs === null) {
      return;
    }
    const delay =
      card.expiresAtEpochMs - clockValue(this.wallNowValue);
    const token = tokenOf(card);
    this.expiryTimer = this.setTimerValue(() => {
      if (!this.isCurrent(token)) {
        return;
      }
      this.expiryTimer = null;
      this.updateButtons();
    }, Math.max(0, delay));
  }

  private clearArmTimer(): void {
    if (this.armTimer !== null) {
      this.clearTimerValue(this.armTimer);
      this.armTimer = null;
    }
  }

  private clearExpiryTimer(): void {
    if (this.expiryTimer !== null) {
      this.clearTimerValue(this.expiryTimer);
      this.expiryTimer = null;
    }
  }

  private isCurrent(token: CardToken): boolean {
    const card = this.cardValue;
    return card !== null && sameCard(card, token);
  }

  private expiredNow(card: NormalizedApprovalCard): boolean {
    if (card.expired) {
      return true;
    }
    if (card.expiresAtEpochMs === null) {
      return false;
    }
    return clockValue(this.wallNowValue) >= card.expiresAtEpochMs;
  }

  private updateButtons(): void {
    const card = this.cardValue;
    const expired = card === null ? true : this.expiredNow(card);
    const armed =
      card !== null &&
      allowIsArmed(
        card.id,
        this.armedCardIdValue,
        clockValue(this.nowValue) - this.shownAtValue,
        expired,
      );
    if (this.allowButtonValue !== null) {
      this.allowButtonValue.disabled = !armed;
    }
    if (this.denyButtonValue !== null) {
      this.denyButtonValue.disabled = expired || this.submittingValue;
    }
    if (this.releaseButtonValue !== null) {
      this.releaseButtonValue.disabled = expired || this.submittingValue;
    }
    if (this.rememberInputValue !== null) {
      this.rememberInputValue.disabled = expired || this.submittingValue;
    }
    if (this.elementValue !== null) {
      this.elementValue.dataset["armed"] = armed ? "true" : "false";
      this.elementValue.dataset["expired"] = expired ? "true" : "false";
    }
    if (this.ttlValue !== null) {
      this.ttlValue.textContent = this.ttlText(card, expired);
    }
  }

  private ttlText(
    card: NormalizedApprovalCard | null,
    expired: boolean,
  ): string {
    if (expired) {
      return "Expired";
    }
    if (card === null || card.expiresAtEpochMs === null) {
      return "";
    }
    const remaining = Math.max(
      0,
      card.expiresAtEpochMs - clockValue(this.wallNowValue),
    );
    return `${Math.ceil(remaining / 1000)} s`;
  }

  private render(card: NormalizedApprovalCard): void {
    this.removeMountedElement();
    const root = this.rootValue ?? defaultOverlayRoot();
    if (root === null) {
      return;
    }
    const document = documentOf(root, this.documentValue);
    const element = createElement(document, "aside");
    if (element === null) {
      return;
    }

    const token = tokenOf(card);
    element.className = "approval-overlay";
    setAttribute(element, "role", "dialog");
    setAttribute(element, "aria-live", "polite");
    setAttribute(element, "aria-modal", "false");
    setAttribute(element, "data-approval-id", card.id);
    setAttribute(element, "data-approval-nonce", card.nonce);
    element.dataset["approvalId"] = card.id;
    element.dataset["nonce"] = card.nonce;

    const header = createElement(document, "header");
    if (header !== null) {
      header.className = "approval-header";
      const title = createElement(document, "strong");
      if (title !== null) {
        title.textContent = card.toolName;
        append(header, title);
      }
      const ttl = createElement(document, "span");
      if (ttl !== null) {
        ttl.className = "approval-ttl";
        this.ttlValue = ttl;
        append(header, ttl);
      }
      append(element, header);
    }

    if (card.riskTags.length > 0) {
      const risks = createElement(document, "p");
      if (risks !== null) {
        risks.className = "approval-risks";
        risks.textContent = card.riskTags.join(", ");
        append(element, risks);
      }
    }

    const command = createElement(document, "pre");
    if (command !== null) {
      command.className = "approval-cmd";
      command.textContent = card.commandSummary;
      append(element, command);
    }

    const rememberLabel = createElement(document, "label");
    if (rememberLabel !== null) {
      rememberLabel.className = "approval-remember";
      const remember = createElement(document, "input");
      if (remember !== null && isInputElement(remember)) {
        remember.type = "checkbox";
        remember.checked = card.rememberForTab;
        remember.disabled = this.expiredNow(card);
        this.rememberInputValue = remember;
        listen(remember, "change", () => {
          this.rememberValue = remember.checked;
        });
        append(rememberLabel, remember);
      }
      const rememberText = createElement(document, "span");
      if (rememberText !== null) {
        rememberText.textContent = `Remember for this tab · active rules: ${
          this.configuredRulesCount || card.activeRulesCount
        }`;
        append(rememberLabel, rememberText);
      }
      append(element, rememberLabel);
    }

    const actions = createElement(document, "div");
    if (actions !== null) {
      actions.className = "approval-actions";
      const allow = this.actionButton(
        document,
        "allow",
        "Allow",
        token,
      );
      const deny = this.actionButton(document, "deny", "Deny", token);
      const release = this.actionButton(
        document,
        "release",
        "Respond in terminal",
        token,
      );
      if (allow !== null) {
        allow.disabled = true;
        this.allowButtonValue = allow;
        append(actions, allow);
      }
      if (deny !== null) {
        this.denyButtonValue = deny;
        append(actions, deny);
      }
      if (release !== null) {
        this.releaseButtonValue = release;
        append(actions, release);
      }
      append(element, actions);
    }

    this.elementValue = element;
    this.mountedRootValue = root;
    this.updateButtons();
    append(root, element);
  }

  private actionButton(
    document: Document | null,
    decision: ApprovalResolution,
    label: string,
    token: CardToken,
  ): HTMLButtonElement | null {
    const element = createElement(document, "button");
    if (element === null || !isButtonElement(element)) {
      return null;
    }
    element.type = "button";
    element.className = `approval-action approval-${decision}`;
    element.dataset["decision"] = decision;
    element.textContent = label;
    const beginGesture = (): void => {
      if (this.isCurrent(token)) {
        this.gesture = { decision, token };
      }
    };
    listen(element, "pointerdown", beginGesture);
    listen(element, "mousedown", beginGesture);
    listen(element, "touchstart", beginGesture);
    listen(element, "click", () => {
      this.handleClick(decision, token);
    });
    listen(element, "keydown", (event: Event) => {
      this.handleKeyDown(event, decision, token);
    });
    return element;
  }

  private handleClick(
    decision: ApprovalResolution,
    token: CardToken,
  ): void {
    const gesture = this.gesture;
    this.gesture = null;
    if (
      gesture !== null &&
      (gesture.decision !== decision ||
        gesture.token.id !== token.id ||
        gesture.token.nonce !== token.nonce)
    ) {
      return;
    }
    this.attempt(decision, token, this.rememberValue);
  }

  private handleKeyDown(
    event: Event,
    decision: ApprovalResolution,
    token: CardToken,
  ): void {
    const key = (event as KeyboardEvent).key;
    if (key !== "Enter" && key !== " " && key !== "Spacebar") {
      return;
    }
    event.preventDefault();
    this.gesture = null;
    this.attempt(decision, token, this.rememberValue);
  }

  private removeMountedElement(): void {
    const element = this.elementValue;
    if (element === null) {
      return;
    }
    const parent =
      element.parentElement ??
      (element as { parentNode?: HTMLElement | null }).parentNode ??
      this.mountedRootValue;
    if (parent === null || parent === undefined) {
      return;
    }
    if (typeof parent.removeChild === "function") {
      try {
        parent.removeChild(element);
        return;
      } catch {
        // Fall through to the children array used by lightweight fake DOMs.
      }
    }
    if (Array.isArray(parent.children)) {
      const index = parent.children.indexOf(element);
      if (index >= 0) {
        parent.children.splice(index, 1);
      }
    }
  }
}

/** Compatibility name used by the shell vocabulary. */
export const ApprovalOverlayView = ApprovalOverlay;

/** Compatibility alias for the reference React contract. */
export type PendingApprovalCard = ApprovalCard;

let sharedOverlay: ApprovalOverlay | null = null;
let sharedOptions: ApprovalOverlayOptions = {};

/** Configure the module-level overlay used by `showApproval`. */
export function configureApprovalOverlay(
  options: ApprovalOverlayOptions,
): ApprovalOverlay {
  sharedOptions = { ...sharedOptions, ...options };
  sharedOverlay?.destroy();
  sharedOverlay = new ApprovalOverlay(sharedOptions);
  return sharedOverlay;
}

/**
 * Module-level entry point of the same contract as
 * `ApprovalOverlay.showApproval`.
 */
export function showApproval(
  card: ApprovalCard,
  focus: FocusHandle,
  target?: HTMLElement | null | ApprovalOverlayOptions,
): void {
  if (isOptions(target)) {
    sharedOverlay?.destroy();
    sharedOptions = { ...sharedOptions, ...target };
    sharedOverlay = new ApprovalOverlay(sharedOptions);
  } else if (target !== undefined) {
    const root = target;
    if (sharedOverlay === null || sharedOverlay.boundRoot !== root) {
      sharedOverlay?.destroy();
      sharedOverlay = new ApprovalOverlay({
        ...sharedOptions,
        root,
      });
    }
  } else if (sharedOverlay === null) {
    sharedOverlay = new ApprovalOverlay(sharedOptions);
  }
  sharedOverlay.showApproval(card, focus);
}

export function hideApproval(): void {
  sharedOverlay?.hide();
}

export function activeApprovalOverlay(): ApprovalOverlay | null {
  return sharedOverlay;
}

function tokenOf(card: NormalizedApprovalCard): CardToken {
  return { id: card.id, nonce: card.nonce };
}

function sameCard(card: NormalizedApprovalCard, token: CardToken): boolean {
  return card.id === token.id && card.nonce === token.nonce;
}

function resolveMonotonic(options: ApprovalOverlayOptions): () => number {
  if (options.now !== undefined) {
    return options.now;
  }
  const clock = options.clock;
  if (typeof clock === "function") {
    return clock;
  }
  if (isRecord(clock)) {
    for (const name of ["now", "nowMs", "monotonic"] as const) {
      const candidate = clock[name];
      if (typeof candidate === "function") {
        return () => Number((candidate as () => number).call(clock));
      }
    }
  }
  const record = options as Readonly<Record<string, unknown>>;
  for (const name of ["nowMs", "monotonic"] as const) {
    const candidate = record[name];
    if (typeof candidate === "function") {
      return () => Number((candidate as () => number).call(options));
    }
  }
  return defaultMonotonicNow;
}

function defaultMonotonicNow(): number {
  const performance = (
    globalThis as {
      performance?: { now?: () => number };
    }
  ).performance;
  if (performance !== undefined && typeof performance.now === "function") {
    return performance.now();
  }
  return typeof Date.now === "function" ? Date.now() : 0;
}

function defaultSetTimeout(handler: () => void, delayMs: number): TimerHandle {
  const setTimer = (
    globalThis as {
      setTimeout?: (callback: () => void, delay: number) => unknown;
    }
  ).setTimeout;
  if (typeof setTimer === "function") {
    return setTimer(handler, delayMs);
  }
  return null;
}

function defaultClearTimeout(handle: TimerHandle): void {
  if (handle === null || handle === undefined) {
    return;
  }
  const clearTimer = (
    globalThis as {
      clearTimeout?: (timer: unknown) => void;
    }
  ).clearTimeout;
  if (typeof clearTimer === "function") {
    clearTimer(handle);
  }
}

function clockValue(read: () => number): number {
  const value = read();
  return Number.isFinite(value) ? value : 0;
}

function defaultOverlayRoot(): HTMLElement | null {
  if (typeof document === "undefined") {
    return null;
  }
  const query = (
    document as {
      querySelector?: <T extends Element>(selector: string) => T | null;
    }
  ).querySelector;
  if (typeof query === "function") {
    const dedicated =
      query<HTMLElement>("#approval-overlay") ??
      query<HTMLElement>("[data-approval-overlay]");
    if (dedicated !== null) {
      return dedicated;
    }
  }
  return document.body ?? null;
}

function documentOf(
  root: HTMLElement,
  configured: Document | null,
): Document | null {
  if (configured !== null) {
    return configured;
  }
  const owner = (root as { ownerDocument?: Document | null }).ownerDocument;
  if (owner !== undefined && owner !== null) {
    return owner;
  }
  return typeof document === "undefined" ? null : document;
}

function createElement(
  document: Document | null,
  tag: string,
): HTMLElement | null {
  if (
    document === null ||
    typeof document.createElement !== "function"
  ) {
    return null;
  }
  return document.createElement(tag);
}

function append(parent: HTMLElement, child: HTMLElement): void {
  if (typeof parent.append === "function") {
    parent.append(child);
    return;
  }
  if (typeof parent.appendChild === "function") {
    parent.appendChild(child);
  }
}

function listen(
  element: HTMLElement,
  type: string,
  listener: (event: Event) => void,
): void {
  if (typeof element.addEventListener === "function") {
    element.addEventListener(type, listener);
  }
}

function setAttribute(
  element: HTMLElement,
  name: string,
  value: string,
): void {
  if (typeof element.setAttribute === "function") {
    element.setAttribute(name, value);
  }
}

function restoreFocus(focus: FocusHandle): void {
  if (typeof focus.focus === "function") {
    focus.focus({ preventScroll: true });
    return;
  }
  if (typeof focus.restore === "function") {
    focus.restore();
    return;
  }
  const element = focus.element;
  if (element !== null && element !== undefined) {
    const target = element as { focus?: (options?: FocusOptions) => void };
    if (typeof target.focus === "function") {
      target.focus({ preventScroll: true });
    }
  }
}

function readGeometry(focus: FocusHandle): FocusGeometry | null {
  const declared = focus.geometry;
  let value: unknown = declared;
  if (typeof declared === "function") {
    try {
      value = declared();
    } catch {
      value = null;
    }
  }
  const fromGeometry = geometryOf(value);
  if (fromGeometry !== null) {
    return fromGeometry;
  }
  const fromFocus = geometryOf(focus);
  if (fromFocus !== null) {
    return fromFocus;
  }
  const element = focus.element;
  if (element !== null && element !== undefined) {
    const dataset = (element as { dataset?: Record<string, string> }).dataset;
    const fromDataset =
      dataset === undefined ? null : geometryOf(dataset);
    if (fromDataset !== null) {
      return fromDataset;
    }
  }
  return null;
}

function geometryOf(value: unknown): FocusGeometry | null {
  if (!isRecord(value)) {
    return null;
  }
  const cols = finiteNumber(value["cols"]);
  const rows = finiteNumber(value["rows"]);
  if (cols === null || rows === null || cols <= 0 || rows <= 0) {
    return null;
  }
  return { cols, rows };
}

function firstText(...values: unknown[]): string | null {
  for (const value of values) {
    if (
      typeof value === "string" &&
      value.length > 0 &&
      !value.includes("\x00")
    ) {
      return value;
    }
  }
  return null;
}

function firstNumber(...values: unknown[]): number | null {
  for (const value of values) {
    const parsed = finiteNumber(value);
    if (parsed !== null) {
      return parsed;
    }
  }
  return null;
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function finiteNonNegative(value: unknown): number | null {
  const parsed = finiteNumber(value);
  return parsed !== null && parsed >= 0 ? parsed : null;
}

function nonNegativeInteger(value: unknown): number {
  if (
    typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value >= 0
  ) {
    return value;
  }
  return 0;
}

function stringList(value: unknown): readonly string[] {
  if (typeof value === "string") {
    return value.length === 0 ? [] : [value];
  }
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(
    (item): item is string => typeof item === "string" && item.length > 0,
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isPromiseLike(value: unknown): value is PromiseLike<unknown> {
  return isRecord(value) && typeof value["then"] === "function";
}

function isRpc(value: unknown): boolean {
  return (
    typeof value === "function" ||
    (isRecord(value) && typeof value["request"] === "function")
  );
}

function isDomNode(value: unknown): boolean {
  return (
    isRecord(value) &&
    (typeof value["tagName"] === "string" ||
      typeof value["nodeType"] === "number" ||
      typeof value["append"] === "function" ||
      typeof value["appendChild"] === "function")
  );
}

function isOptions(value: unknown): value is ApprovalOverlayOptions {
  if (!isRecord(value)) {
    return false;
  }
  return (
    "root" in value ||
    "document" in value ||
    "rpc" in value ||
    "now" in value ||
    "nowMs" in value ||
    "monotonic" in value ||
    "wallNow" in value ||
    "clock" in value ||
    "setTimeout" in value ||
    "clearTimeout" in value ||
    "armDelayMs" in value ||
    "onDecide" in value ||
    "onRelease" in value ||
    "activeRulesCount" in value
  );
}

function isButtonElement(
  element: HTMLElement,
): element is HTMLButtonElement {
  return (
    typeof (element as { disabled?: unknown }).disabled === "boolean" ||
    (element as { tagName?: string }).tagName === "BUTTON"
  );
}

function isInputElement(
  element: HTMLElement,
): element is HTMLInputElement {
  return (
    typeof (element as { checked?: unknown }).checked === "boolean" ||
    (element as { tagName?: string }).tagName === "INPUT"
  );
}
