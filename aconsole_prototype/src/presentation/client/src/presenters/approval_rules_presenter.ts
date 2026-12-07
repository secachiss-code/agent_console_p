/**
 * Remove one session-scoped Allow or Deny rule.
 *
 * W22 owns the browser side of ``approval.removeRule``: it sends exactly one
 * ``{session_id, rule_id}`` command through the W03 request surface and updates
 * the rendered list only after the server confirms that the same rule was
 * removed. A refusal leaves both the stored row and the current focus in place.
 *
 * Rules are kept per session. A late answer for session A can therefore never
 * remove a row from session B, even when both sessions happen to use the same
 * rule id. The pending map is keyed by ``(session_id, rule_id)`` too, so a
 * double click joins one request instead of issuing two deletions.
 *
 * The presenter does not evaluate Allow/Deny itself. T10 remains the single
 * matcher on the server; the client only removes the confirmed row so the next
 * request for that action is pending again.
 */

/** The live method registered by W02/T11 for the W22 server seam. */
export const APPROVAL_REMOVE_RULE_METHOD = "approval.removeRule" as const;

export type ApprovalRuleEffect = "allow" | "deny";

/** Convenience aliases used by the W25 list view and older fixtures. */
export type ApprovalRule = ApprovalRuleLike;
export type ApprovalRuleView = ApprovalRuleLike;
export type SessionApprovalRule = ApprovalRuleLike;

/**
 * One rule as delivered by the daemon or supplied by a W25 fixture.
 *
 * Both camelCase and snake_case spellings are accepted. The id is the stable
 * rule id; effect falls back to decision/behavior for older fixtures.
 */
export interface ApprovalRuleLike {
  readonly id?: string;
  readonly ruleId?: string;
  readonly rule_id?: string;
  readonly sessionId?: string;
  readonly session_id?: string;
  readonly tabId?: string;
  readonly tab_id?: string;
  readonly effect?: string;
  readonly decision?: string;
  readonly behavior?: string;
  readonly scope?: string;
  readonly commandPrefix?: string;
  readonly command_prefix?: string;
  readonly riskTag?: string;
  readonly risk_tag?: string;
  readonly riskTags?: readonly string[] | string;
  readonly risk_tags?: readonly string[] | string;
  readonly toolName?: string;
  readonly tool_name?: string;
  readonly createdAtEpochMs?: number;
  readonly created_at_epoch_ms?: number;
}

/** The smallest W03 surface this presenter needs. */
export interface RemoveRuleRpc {
  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown>;
}

/**
 * The part of W25 that W22 updates.
 *
 * Focus is optional: when the view can report the focused row, W22 moves it to
 * the next remaining row after a confirmed deletion. On a refusal the view is
 * not re-rendered, so the refused row and its focus stay untouched.
 */
export interface ApprovalRulesView {
  renderRules(
    sessionId: string,
    rules: readonly ApprovalRuleLike[],
  ): void;
  focusedRuleId?(): string | null;
  focusRule?(ruleId: string | null): void;
}

/** A refusal or malformed success response rendered next to the list. */
export interface ApprovalRuleDiagnostic {
  readonly code: number | string | null;
  readonly message: string;
  readonly reason: string | null;
  readonly sessionId: string;
  readonly ruleId: string;
}

export type ApprovalRuleRemovalStatus =
  | "removed"
  | "not-removed"
  | "refused"
  | "invalid-response"
  | "ignored";

/** One completed (or deliberately ignored) removal gesture. */
export interface ApprovalRuleRemovalOutcome {
  readonly status: ApprovalRuleRemovalStatus;
  readonly sessionId: string;
  readonly ruleId: string;
  readonly response: unknown;
  readonly error: unknown;
}

export interface ApprovalRulesPresenterDependencies {
  readonly rpc: RemoveRuleRpc;
  readonly view?: ApprovalRulesView | null;
  readonly render?: (
    sessionId: string,
    rules: readonly ApprovalRuleLike[],
  ) => void;
  readonly sessionId?: string | null;
  readonly rules?: readonly ApprovalRuleLike[];
  /** A W04 store or a small spy exposing the selected session id. */
  readonly store?: { readonly activeSessionId: string | null };
  readonly getSessionId?: () => string | null;
}

type ParsedRemoval =
  | {
      readonly kind: "result";
      readonly removed: boolean;
      readonly ruleId: string | null;
      readonly sessionId: string | null;
      readonly value: unknown;
    }
  | {
      readonly kind: "invalid";
      readonly message: string;
      readonly code: number | string | null;
      readonly reason: string | null;
      readonly value: unknown;
    }
  | {
      readonly kind: "refused";
      readonly message: string;
      readonly code: number | string | null;
      readonly reason: string | null;
      readonly value: unknown;
    };

/**
 * Drive the remove action of the scoped rules list.
 *
 * ``removeRule(sessionId, ruleId)`` resolves after a handled refusal so the
 * list can keep the row and show the diagnostic. Invalid ids are programming
 * errors and reject before any RPC is sent.
 */
export class ApprovalRulesPresenter {
  private readonly rpc: RemoveRuleRpc;

  private readonly view: ApprovalRulesView | null;

  private readonly renderCallback:
    | ((sessionId: string, rules: readonly ApprovalRuleLike[]) => void)
    | null;

  private readonly sessionSource: (() => string | null) | null;

  private readonly store:
    | { readonly activeSessionId: string | null }
    | null;

  private readonly rulesBySession = new Map<string, ApprovalRuleLike[]>();

  private readonly pendingRemovals = new Map<string, Promise<void>>();

  private sessionIdValue: string | null = null;

  private observedSessionId: string | null = null;

  private generation = 0;

  private ignoredValue = 0;

  private errorValue: unknown = null;

  private diagnosticValue: ApprovalRuleDiagnostic | null = null;

  private outcomeValue: ApprovalRuleRemovalOutcome | null = null;

  constructor(rpc: RemoveRuleRpc, view?: ApprovalRulesView | null);
  constructor(dependencies: ApprovalRulesPresenterDependencies);
  constructor(
    rpcOrDependencies: RemoveRuleRpc | ApprovalRulesPresenterDependencies,
    view?: ApprovalRulesView | null,
  ) {
    if (isRemoveRuleRpc(rpcOrDependencies)) {
      this.rpc = rpcOrDependencies;
      this.view = view ?? null;
      this.renderCallback = null;
      this.sessionSource = null;
      this.store = null;
      this.observedSessionId = null;
      return;
    }

    this.rpc = rpcOrDependencies.rpc;
    this.view = rpcOrDependencies.view ?? null;
    this.renderCallback = rpcOrDependencies.render ?? null;
    this.sessionSource = rpcOrDependencies.getSessionId ?? null;
    this.store = rpcOrDependencies.store ?? null;
    const sessionId = normalizedNullable(rpcOrDependencies.sessionId);
    const rules = rpcOrDependencies.rules;
    if (sessionId === null && rules !== undefined) {
      this.sessionIdValue = inferSession(rules);
    } else {
      this.sessionIdValue = sessionId;
    }
    this.observedSessionId = this.readSession();
    if (this.sessionIdValue !== null && rules !== undefined) {
      this.rulesBySession.set(this.sessionIdValue, [...rules]);
    } else if (rules !== undefined && rules.length > 0) {
      const inferred = inferSession(rules);
      if (inferred !== null) {
        this.sessionIdValue = inferred;
        this.observedSessionId = inferred;
        this.rulesBySession.set(inferred, [...rules]);
      }
    }
  }

  /** The session whose list is currently displayed, or null. */
  get currentSessionId(): string | null {
    return this.observeSession();
  }

  /** Alias used by callers that spell the selection as active. */
  get activeSessionId(): string | null {
    return this.currentSessionId;
  }

  /** The rows of the current session, preserving the server order. */
  get rules(): readonly ApprovalRuleLike[] {
    const sessionId = this.currentSessionId;
    return sessionId === null ? [] : this.rulesFor(sessionId);
  }

  /** Alias used by list views. */
  get rows(): readonly ApprovalRuleLike[] {
    return this.rules;
  }

  /** True while at least one removal waits for its answer. */
  get pending(): boolean {
    return this.pendingRemovals.size > 0;
  }

  get pendingCount(): number {
    return this.pendingRemovals.size;
  }

  /** Number of late answers ignored because the list/session moved on. */
  get ignoredResponses(): number {
    return this.ignoredValue;
  }

  get lastError(): unknown {
    return this.errorValue;
  }

  /** Alias for views that read a generic error field. */
  get error(): unknown {
    return this.errorValue;
  }

  get lastDiagnostic(): ApprovalRuleDiagnostic | null {
    return this.diagnosticValue;
  }

  get diagnostic(): ApprovalRuleDiagnostic | null {
    return this.diagnosticValue;
  }

  get lastOutcome(): ApprovalRuleRemovalOutcome | null {
    return this.outcomeValue;
  }

  /** Select the session whose rules are rendered. */
  selectSession(sessionId: string): void {
    this.sessionIdValue = requiredId(sessionId, "sessionId");
    this.observeSession();
  }

  /**
   * Replace the confirmed rules of one session.
   *
   * The copy prevents a caller from mutating the rendered list behind the
   * presenter's back. Replacing a list also invalidates an older removal
   * answer, so it cannot delete a row from the refreshed revision.
   */
  setRules(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    const safeSession = requiredId(sessionId, "sessionId");
    this.sessionIdValue = safeSession;
    this.observeSession();
    this.generation += 1;
    this.rulesBySession.set(safeSession, [...rules]);
    this.render(safeSession);
  }

  /** Alias used by W25 when it hands the confirmed list to W22. */
  loadRules(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    this.setRules(sessionId, rules);
  }

  /** Alias for the list-view entry point. */
  renderRules(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    this.setRules(sessionId, rules);
  }

  replaceRules(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    this.setRules(sessionId, rules);
  }

  /** Rows of an explicitly named session, copied from the internal store. */
  rulesFor(sessionId: string): readonly ApprovalRuleLike[] {
    const safeSession = requiredId(sessionId, "sessionId");
    return [...(this.rulesBySession.get(safeSession) ?? [])];
  }

  listRules(sessionId: string = this.currentSessionId ?? ""): readonly ApprovalRuleLike[] {
    if (sessionId.length === 0) {
      return [];
    }
    return this.rulesFor(sessionId);
  }

  ruleIds(sessionId: string = this.currentSessionId ?? ""): readonly string[] {
    if (sessionId.length === 0) {
      return [];
    }
    return this.rulesFor(sessionId)
      .map((rule) => ruleIdOf(rule))
      .filter((id): id is string => id !== null);
  }

  hasRule(sessionId: string, ruleId: string): boolean {
    return this.findRule(sessionId, ruleId) !== null;
  }

  findRule(
    sessionId: string,
    ruleId: string,
  ): ApprovalRuleLike | null {
    const safeRule = requiredId(ruleId, "ruleId");
    return (
      this.rulesFor(sessionId).find(
        (rule) => ruleIdOf(rule) === safeRule,
      ) ?? null
    );
  }

  isPending(sessionId?: string, ruleId?: string): boolean {
    if (sessionId === undefined) {
      return this.pending;
    }
    if (ruleId === undefined) {
      for (const key of this.pendingRemovals.keys()) {
        if (key.startsWith(`${sessionId}\u0000`)) {
          return true;
        }
      }
      return false;
    }
    return this.pendingRemovals.has(pendingKey(sessionId, ruleId));
  }

  /**
   * Remove one rule from the current session after server confirmation.
   *
   * A second click on the same ``(session, rule)`` joins the in-flight promise.
   * A later replay is sent again and is safe: when the server reports
   * ``removed=false`` the already-removed row is simply absent.
   */
  removeRule(sessionId: string, ruleId: string): Promise<void> {
    const safeSession = requiredId(sessionId, "sessionId");
    const safeRule = requiredId(ruleId, "ruleId");
    const key = pendingKey(safeSession, safeRule);
    const existing = this.pendingRemovals.get(key);
    if (existing !== undefined) {
      return existing;
    }

    this.observeSession();
    this.errorValue = null;
    this.diagnosticValue = null;
    const generation = this.generation;
    const task = this.sendRemoval(
      safeSession,
      safeRule,
      generation,
    );
    this.pendingRemovals.set(key, task);
    void task.then(
      () => this.clearPending(key, task),
      () => this.clearPending(key, task),
    );
    return task;
  }

  /** Alias matching the repository/use-case wording. */
  remove(sessionId: string, ruleId: string): Promise<void> {
    return this.removeRule(sessionId, ruleId);
  }

  /** Compatibility alias for the W22 card wording. */
  deleteRule(sessionId: string, ruleId: string): Promise<void> {
    return this.removeRule(sessionId, ruleId);
  }

  delete(sessionId: string, ruleId: string): Promise<void> {
    return this.removeRule(sessionId, ruleId);
  }

  clearDiagnostic(): void {
    this.diagnosticValue = null;
    this.errorValue = null;
  }

  private async sendRemoval(
    sessionId: string,
    ruleId: string,
    generation: number,
  ): Promise<void> {
    let response: unknown;
    try {
      response = await this.rpc.request(APPROVAL_REMOVE_RULE_METHOD, {
        session_id: sessionId,
        rule_id: ruleId,
      });
    } catch (error) {
      if (!this.isCurrent(sessionId, generation)) {
        this.recordIgnored(sessionId, ruleId, null, error);
        return;
      }
      this.errorValue = error;
      this.diagnosticValue = diagnosticFrom(error, sessionId, ruleId);
      this.outcomeValue = {
        status: "refused",
        sessionId,
        ruleId,
        response: null,
        error,
      };
      return;
    }

    if (!this.isCurrent(sessionId, generation)) {
      this.recordIgnored(sessionId, ruleId, response, null);
      return;
    }

    const parsed = parseRemoval(response);
    if (parsed.kind === "refused" || parsed.kind === "invalid") {
      this.errorValue = parsed.value;
      this.diagnosticValue = {
        code: parsed.code,
        message: parsed.message,
        reason: parsed.reason,
        sessionId,
        ruleId,
      };
      this.outcomeValue = {
        status: parsed.kind === "invalid" ? "invalid-response" : "refused",
        sessionId,
        ruleId,
        response,
        error: parsed.value,
      };
      return;
    }

    if (parsed.sessionId !== null && parsed.sessionId !== sessionId) {
      this.refuseResult(
        sessionId,
        ruleId,
        response,
        "response-session-mismatch",
        "approval.removeRule answered for another session",
      );
      return;
    }
    if (parsed.ruleId !== null && parsed.ruleId !== ruleId) {
      this.refuseResult(
        sessionId,
        ruleId,
        response,
        "response-rule-mismatch",
        "approval.removeRule answered for another rule",
      );
      return;
    }

    if (!parsed.removed) {
      this.outcomeValue = {
        status: "not-removed",
        sessionId,
        ruleId,
        response,
        error: null,
      };
      return;
    }

    const index = this.indexInSession(sessionId, ruleId);
    if (index < 0) {
      // The server confirmed a replay of a row that is already absent.
      this.outcomeValue = {
        status: "not-removed",
        sessionId,
        ruleId,
        response,
        error: null,
      };
      return;
    }

    const focused =
      this.view?.focusedRuleId?.() === ruleId;
    this.removeFromSession(sessionId, ruleId);
    this.outcomeValue = {
      status: "removed",
      sessionId,
      ruleId,
      response,
      error: null,
    };
    this.render(sessionId);
    if (focused) {
      this.focusAfterRemoval(sessionId, index);
    }
  }

  private refuseResult(
    sessionId: string,
    ruleId: string,
    response: unknown,
    reason: string,
    message: string,
  ): void {
    this.errorValue = response;
    this.diagnosticValue = {
      code: null,
      message,
      reason,
      sessionId,
      ruleId,
    };
    this.outcomeValue = {
      status: "invalid-response",
      sessionId,
      ruleId,
      response,
      error: response,
    };
  }

  private recordIgnored(
    sessionId: string,
    ruleId: string,
    response: unknown,
    error: unknown,
  ): void {
    this.ignoredValue += 1;
    this.outcomeValue = {
      status: "ignored",
      sessionId,
      ruleId,
      response,
      error,
    };
  }

  private clearPending(key: string, task: Promise<void>): void {
    if (this.pendingRemovals.get(key) === task) {
      this.pendingRemovals.delete(key);
    }
  }

  private indexInSession(sessionId: string, ruleId: string): number {
    return (this.rulesBySession.get(sessionId) ?? []).findIndex(
      (rule) => ruleIdOf(rule) === ruleId,
    );
  }

  private removeFromSession(sessionId: string, ruleId: string): void {
    const rows = this.rulesBySession.get(sessionId);
    if (rows === undefined) {
      return;
    }
    this.rulesBySession.set(
      sessionId,
      rows.filter((rule) => ruleIdOf(rule) !== ruleId),
    );
  }

  private focusAfterRemoval(sessionId: string, removedIndex: number): void {
    const rows = this.rulesBySession.get(sessionId) ?? [];
    const next = rows[Math.min(removedIndex, rows.length - 1)] ?? null;
    this.view?.focusRule?.(next === null ? null : ruleIdOf(next));
  }

  private render(sessionId: string): void {
    if (this.currentSessionId !== sessionId) {
      return;
    }
    const rows = this.rulesFor(sessionId);
    try {
      if (this.view !== null) {
        this.view.renderRules(sessionId, rows);
      } else {
        this.renderCallback?.(sessionId, rows);
      }
    } catch (error) {
      this.errorValue = error;
    }
  }

  private isCurrent(sessionId: string, generation: number): boolean {
    const current = this.observeSession();
    return (
      this.generation === generation &&
      (current === null || current === sessionId)
    );
  }

  private observeSession(): string | null {
    const current = this.readSession();
    if (current !== this.observedSessionId) {
      this.observedSessionId = current;
      this.generation += 1;
    }
    return current;
  }

  private readSession(): string | null {
    if (this.sessionSource !== null) {
      return normalizedNullable(this.sessionSource());
    }
    if (this.store !== null) {
      return normalizedNullable(this.store.activeSessionId);
    }
    return this.sessionIdValue;
  }
}

/** Alias for callers that name the presenter in the singular. */
export { ApprovalRulesPresenter as ApprovalRulePresenter };

/** Normalize the stable id of a rule, accepting all contract spellings. */
export function approvalRuleId(rule: ApprovalRuleLike): string | null {  return ruleIdOf(rule);
}

/** Normalize Allow/Deny without evaluating any scope. */
export function approvalRuleEffect(
  rule: ApprovalRuleLike,
): ApprovalRuleEffect | string | null {
  const effect = firstText(rule.effect, rule.decision, rule.behavior);
  return effect === null ? null : effect.trim().toLowerCase();
}

function parseRemoval(value: unknown): ParsedRemoval {
  if (value === true || value === false) {
    return {
      kind: "result",
      removed: value,
      ruleId: null,
      sessionId: null,
      value,
    };
  }
  const root = asRecord(value);
  if (root === null) {
    return {
      kind: "invalid",
      message: "approval.removeRule response is not an object",
      code: null,
      reason: "invalid-response",
      value,
    };
  }

  const error = asRecord(root["error"]);
  if (error !== null) {
    return {
      kind: "refused",
      message: messageFrom(error, "approval.removeRule was refused"),
      code: codeOf(error) ?? codeOf(root),
      reason: reasonFrom(error) ?? reasonFrom(root),
      value: error,
    };
  }

  const result =
    asRecord(root["result"]) ??
    asRecord(asRecord(root["data"])?.["result"]) ??
    asRecord(root["data"]) ??
    root;
  const removedField =
    result["removed"] ?? result["deleted"] ?? result["success"];
  if (typeof removedField !== "boolean") {
    return {
      kind: "invalid",
      message:
        "approval.removeRule response is missing the removed flag",
      code: codeOf(result) ?? codeOf(root),
      reason: reasonFrom(result) ?? "invalid-response",
      value,
    };
  }

  return {
    kind: "result",
    removed: removedField,
    ruleId: firstText(
      result["rule_id"],
      result["ruleId"],
      result["id"],
      root["rule_id"],
      root["ruleId"],
    ),
    sessionId: firstText(
      result["session_id"],
      result["sessionId"],
      root["session_id"],
      root["sessionId"],
    ),
    value,
  };
}

function diagnosticFrom(
  error: unknown,
  sessionId: string,
  ruleId: string,
): ApprovalRuleDiagnostic {
  const root = asRecord(error);
  const data = asRecord(root?.["data"]);
  const details = asRecord(data?.["details"]) ?? asRecord(root?.["details"]);
  return {
    code: codeOf(root) ?? codeOf(data),
    message: messageFrom(error, "approval.removeRule failed"),
    reason:
      firstText(details?.["reason"]) ??
      firstText(data?.["reason"]) ??
      firstText(root?.["reason"]),
    sessionId,
    ruleId,
  };
}

function codeOf(
  value: Readonly<Record<string, unknown>> | null,
): number | string | null {
  if (value === null) {
    return null;
  }
  const code = value["code"];
  if (typeof code === "number" && Number.isFinite(code)) {
    return code;
  }
  if (typeof code === "string" && code.length > 0) {
    return code;
  }
  return null;
}

function reasonFrom(value: unknown): string | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const data = asRecord(root["data"]);
  const details =
    asRecord(data?.["details"]) ?? asRecord(root["details"]);
  return (
    firstText(details?.["reason"]) ??
    firstText(data?.["reason"]) ??
    firstText(root["reason"])
  );
}

function messageFrom(value: unknown, fallback: string): string {
  const root = asRecord(value);
  if (root !== null) {
    const data = asRecord(root["data"]);
    return (
      firstText(root["message"], root["detail"]) ??
      firstText(data?.["message"], data?.["detail"]) ??
      fallback
    );
  }
  return typeof value === "string" && value.length > 0 ? value : fallback;
}

function ruleIdOf(rule: ApprovalRuleLike): string | null {
  return firstText(rule.id, rule.ruleId, rule.rule_id);
}

function inferSession(rules: readonly ApprovalRuleLike[]): string | null {
  for (const rule of rules) {
    const sessionId = firstText(
      rule.sessionId,
      rule.session_id,
      rule.tabId,
      rule.tab_id,
    );
    if (sessionId !== null) {
      return sessionId;
    }
  }
  return null;
}

function firstText(
  ...values: readonly unknown[]
): string | null {
  for (const value of values) {
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

function normalizedNullable(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function isRemoveRuleRpc(
  value: RemoveRuleRpc | ApprovalRulesPresenterDependencies,
): value is RemoveRuleRpc {
  return "request" in value && typeof value.request === "function";
}

function pendingKey(sessionId: string, ruleId: string): string {
  return `${sessionId}\u0000${ruleId}`;
}

function requiredId(value: string, field: string): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value.includes("\x00")
  ) {
    throw new TypeError(`${field} must be a non-empty string`);
  }
  return value;
}
