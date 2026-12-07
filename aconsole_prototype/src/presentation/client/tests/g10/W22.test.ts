import { describe, expect, it } from "vitest";

import {
  APPROVAL_REMOVE_RULE_METHOD,
  ApprovalRulesPresenter,
  type ApprovalRuleLike,
  type ApprovalRulesView,
  type RemoveRuleRpc,
} from "../../src/presenters/approval_rules_presenter";

type Effect = "allow" | "deny" | "pending";

interface RpcCall {
  readonly method: string;
  readonly params: Readonly<Record<string, unknown>>;
}

interface Waiter {
  readonly call: RpcCall;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason?: unknown) => void;
}

const SESSION_A = "ses_w22_a";
const SESSION_B = "ses_w22_b";

function rule(
  id: string,
  effect: "allow" | "deny",
  scope: string,
  sessionId: string = SESSION_A,
): ApprovalRuleLike {
  return { id, effect, scope, sessionId };
}

/** A fake T10 surface: rules are stored per session and matched by exact scope. */
class FakeRuleBackend implements RemoveRuleRpc {
  readonly calls: RpcCall[] = [];

  readonly bySession = new Map<string, ApprovalRuleLike[]>();

  failNext: unknown = null;

  defer = false;

  mismatchRule = false;

  private readonly waiters: Array<Waiter | null> = [];

  seed(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    this.bySession.set(sessionId, [...rules]);
  }

  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown> {
    const call: RpcCall = { method, params: { ...params } };
    this.calls.push(call);
    if (this.failNext !== null) {
      const error = this.failNext;
      this.failNext = null;
      return Promise.reject(error);
    }
    if (this.defer) {
      return new Promise<unknown>((resolve, reject) => {
        this.waiters.push({ call, resolve, reject });
      });
    }
    return Promise.resolve(this.commit(call));
  }

  resolveCall(index: number): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred call at ${index}`);
    }
    this.waiters[index] = null;
    waiter.resolve(this.commit(waiter.call));
  }

  rejectCall(index: number, error: unknown): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred call at ${index}`);
    }
    this.waiters[index] = null;
    waiter.reject(error);
  }

  decide(sessionId: string, scope: string): Effect {
    let allowed = false;
    for (const row of this.bySession.get(sessionId) ?? []) {
      if (row.scope !== scope) {
        continue;
      }
      if (row.effect === "deny") {
        return "deny";
      }
      if (row.effect === "allow") {
        allowed = true;
      }
    }
    return allowed ? "allow" : "pending";
  }

  private commit(call: RpcCall): Readonly<Record<string, unknown>> {
    expect(call.method).toBe(APPROVAL_REMOVE_RULE_METHOD);
    const sessionId = String(call.params["session_id"] ?? "");
    const ruleId = String(call.params["rule_id"] ?? "");
    const rows = this.bySession.get(sessionId) ?? [];
    const index = rows.findIndex((row) => row.id === ruleId);
    if (index < 0) {
      return { rule_id: ruleId, removed: false };
    }
    rows.splice(index, 1);
    return {
      rule_id: this.mismatchRule ? `other_${ruleId}` : ruleId,
      session_id: sessionId,
      removed: true,
    };
  }
}

class FakeRulesView implements ApprovalRulesView {
  renderedSessionId: string | null = null;

  renderedIds: readonly string[] = [];

  focusId: string | null = null;

  readonly focusCalls: Array<string | null> = [];

  readonly renders: Array<{
    readonly sessionId: string;
    readonly ids: readonly string[];
  }> = [];

  renderRules(
    sessionId: string,
    rules: readonly ApprovalRuleLike[],
  ): void {
    this.renderedSessionId = sessionId;
    this.renderedIds = rules.map((row) => String(row.id));
    this.renders.push({ sessionId, ids: this.renderedIds });
    // A real list rebuild drops the old DOM node, so W22 must move focus.
    this.focusId = null;
  }

  focusedRuleId(): string | null {
    return this.focusId;
  }

  focusRule(ruleId: string | null): void {
    this.focusId = ruleId;
    this.focusCalls.push(ruleId);
  }
}

const ALLOW = rule("rule_allow", "allow", "git status");
const DENY = rule("rule_deny", "deny", "rm -rf build");
const OTHER_DENY = rule("rule_deny", "deny", "rm -rf build", SESSION_B);

function setup(): {
  readonly backend: FakeRuleBackend;
  readonly view: FakeRulesView;
  readonly presenter: ApprovalRulesPresenter;
} {
  const backend = new FakeRuleBackend();
  backend.seed(SESSION_A, [ALLOW, DENY]);
  backend.seed(SESSION_B, [OTHER_DENY]);
  const view = new FakeRulesView();
  const presenter = new ApprovalRulesPresenter({
    rpc: backend,
    view,
    sessionId: SESSION_A,
  });
  presenter.setRules(SESSION_B, [OTHER_DENY]);
  presenter.setRules(SESSION_A, [ALLOW, DENY]);
  return { backend, view, presenter };
}

describe("W22 remove a session approval rule from the list", () => {
  it("removes the confirmed Deny, keeps Allow, and makes its action pending again", async () => {
    const { backend, view, presenter } = setup();

    expect(backend.decide(SESSION_A, "git status")).toBe("allow");
    expect(backend.decide(SESSION_A, "rm -rf build")).toBe("deny");
    expect(view.renderedIds).toEqual(["rule_allow", "rule_deny"]);
    view.focusId = "rule_deny";

    await presenter.removeRule(SESSION_A, "rule_deny");

    expect(backend.calls).toEqual([
      {
        method: APPROVAL_REMOVE_RULE_METHOD,
        params: {
          session_id: SESSION_A,
          rule_id: "rule_deny",
        },
      },
    ]);
    expect(presenter.rules.map((row) => row.id)).toEqual(["rule_allow"]);
    expect(view.renderedSessionId).toBe(SESSION_A);
    expect(view.renderedIds).toEqual(["rule_allow"]);
    expect(presenter.hasRule(SESSION_A, "rule_deny")).toBe(false);
    expect(presenter.hasRule(SESSION_A, "rule_allow")).toBe(true);

    // The Allow rule and the foreign session with the same id are untouched.
    expect(backend.decide(SESSION_A, "git status")).toBe("allow");
    expect(backend.decide(SESSION_A, "rm -rf build")).toBe("pending");
    expect(presenter.rulesFor(SESSION_B).map((row) => row.id)).toEqual([
      "rule_deny",
    ]);
    expect(backend.decide(SESSION_B, "rm -rf build")).toBe("deny");

    // Focus moves to the next remaining row after the focused Deny vanished.
    expect(view.focusCalls).toEqual(["rule_allow"]);
    expect(view.focusId).toBe("rule_allow");
    expect(presenter.lastOutcome).toMatchObject({
      status: "removed",
      sessionId: SESSION_A,
      ruleId: "rule_deny",
    });
  });

  it("is replay-safe: a repeated deletion changes neither Allow nor the list", async () => {
    const { backend, view, presenter } = setup();

    await presenter.removeRule(SESSION_A, "rule_deny");
    const rendersAfterFirst = view.renders.length;
    view.focusId = "rule_allow";

    await presenter.removeRule(SESSION_A, "rule_deny");

    expect(backend.calls).toHaveLength(2);
    expect(backend.calls[1]).toEqual({
      method: APPROVAL_REMOVE_RULE_METHOD,
      params: {
        session_id: SESSION_A,
        rule_id: "rule_deny",
      },
    });
    expect(presenter.rules.map((row) => row.id)).toEqual(["rule_allow"]);
    expect(view.renderedIds).toEqual(["rule_allow"]);
    expect(view.renders).toHaveLength(rendersAfterFirst);
    expect(view.focusId).toBe("rule_allow");
    expect(presenter.lastOutcome).toMatchObject({
      status: "not-removed",
      ruleId: "rule_deny",
    });
    expect(backend.decide(SESSION_A, "rm -rf build")).toBe("pending");
    expect(backend.decide(SESSION_A, "git status")).toBe("allow");
  });

  it("keeps the row and focus when the server refuses the deletion", async () => {
    const { backend, view, presenter } = setup();
    const refusal = {
      code: 2003,
      message: "approval rule is not removable",
      data: {
        details: { reason: "rule-scope" },
      },
    };
    backend.failNext = refusal;
    view.focusId = "rule_deny";
    const rendersBefore = view.renders.length;

    await presenter.removeRule(SESSION_A, "rule_deny");

    expect(backend.calls).toHaveLength(1);
    expect(presenter.pending).toBe(false);
    expect(presenter.rules.map((row) => row.id)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);
    expect(view.renderedIds).toEqual(["rule_allow", "rule_deny"]);
    expect(view.renders).toHaveLength(rendersBefore);
    expect(view.focusId).toBe("rule_deny");
    expect(view.focusCalls).toEqual([]);
    expect(presenter.lastError).toBe(refusal);
    expect(presenter.lastDiagnostic).toMatchObject({
      code: 2003,
      reason: "rule-scope",
      sessionId: SESSION_A,
      ruleId: "rule_deny",
    });
    expect(backend.decide(SESSION_A, "rm -rf build")).toBe("deny");
    expect(backend.decide(SESSION_A, "git status")).toBe("allow");

    // Allow and Deny are independent: deleting Allow leaves Deny visible.
    await presenter.removeRule(SESSION_A, "rule_allow");

    expect(presenter.rules.map((row) => row.id)).toEqual(["rule_deny"]);
    expect(view.renderedIds).toEqual(["rule_deny"]);
    expect(backend.decide(SESSION_A, "rm -rf build")).toBe("deny");
  });

  it("joins a double click into one request and keeps the pending guard per rule", async () => {
    const { backend, presenter } = setup();
    backend.defer = true;

    const first = presenter.removeRule(SESSION_A, "rule_deny");
    const second = presenter.removeRule(SESSION_A, "rule_deny");

    expect(second).toBe(first);
    expect(backend.calls).toHaveLength(1);
    expect(presenter.pendingCount).toBe(1);
    expect(presenter.isPending(SESSION_A, "rule_deny")).toBe(true);
    expect(presenter.isPending(SESSION_A, "rule_allow")).toBe(false);
    expect(presenter.isPending(SESSION_B)).toBe(false);

    backend.resolveCall(0);
    await first;
    await second;

    expect(presenter.pending).toBe(false);
    expect(presenter.rules.map((row) => row.id)).toEqual(["rule_allow"]);
  });

  it("ignores a late answer after another session replaced the list", async () => {
    const { backend, view, presenter } = setup();
    backend.defer = true;
    view.focusId = "rule_deny";

    const oldRemoval = presenter.removeRule(SESSION_A, "rule_deny");
    presenter.setRules(SESSION_B, [OTHER_DENY]);

    expect(presenter.currentSessionId).toBe(SESSION_B);
    expect(view.renderedSessionId).toBe(SESSION_B);
    expect(view.renderedIds).toEqual(["rule_deny"]);

    backend.resolveCall(0);
    await oldRemoval;

    expect(presenter.currentSessionId).toBe(SESSION_B);
    expect(presenter.rules.map((row) => row.id)).toEqual(["rule_deny"]);
    expect(view.renderedSessionId).toBe(SESSION_B);
    expect(view.renderedIds).toEqual(["rule_deny"]);
    expect(presenter.ignoredResponses).toBe(1);
    expect(presenter.lastOutcome).toMatchObject({
      status: "ignored",
      sessionId: SESSION_A,
      ruleId: "rule_deny",
    });
    // The stale answer did not silently rewrite the old session either.
    expect(presenter.rulesFor(SESSION_A).map((row) => row.id)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);
  });

  it("rejects invalid ids before any RPC and refuses a mismatched response", async () => {
    const { backend, view, presenter } = setup();

    expect(() => presenter.removeRule("", "rule_deny")).toThrow(TypeError);
    expect(() => presenter.removeRule(SESSION_A, "")).toThrow(TypeError);
    expect(backend.calls).toEqual([]);

    backend.mismatchRule = true;
    await presenter.removeRule(SESSION_A, "rule_deny");

    expect(backend.calls).toHaveLength(1);
    expect(presenter.rules.map((row) => row.id)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);
    expect(view.renderedIds).toEqual(["rule_allow", "rule_deny"]);
    expect(presenter.lastDiagnostic).toMatchObject({
      reason: "response-rule-mismatch",
      sessionId: SESSION_A,
      ruleId: "rule_deny",
    });
    expect(presenter.lastOutcome?.status).toBe("invalid-response");
  });
});
