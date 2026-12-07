import { describe, expect, it } from "vitest";

import {
  APPROVAL_REMOVE_RULE_METHOD,
  ApprovalRulesPresenter,
  type ApprovalRuleLike,
  type RemoveRuleRpc,
} from "../../src/presenters/approval_rules_presenter";
import {
  ApprovalRulesView,
  sortApprovalRules,
} from "../../src/views/approval_rules_view";

type Listener = (event: FakeEvent) => void;

interface FakeEvent {
  readonly type: string;
  readonly target: FakeElement;
  readonly currentTarget: FakeElement;
  readonly key: string;
  readonly repeat: boolean;
  readonly defaultPrevented: boolean;
  readonly propagationStopped: boolean;
  preventDefault(): void;
  stopPropagation(): void;
}

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  id = "";

  tabIndex = -1;

  disabled = false;

  type = "";

  parentElement: FakeElement | null = null;

  private ownText = "";

  private readonly listeners = new Map<string, Listener[]>();

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  get textContent(): string {
    return this.ownText + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value: string) {
    this.ownText = String(value);
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
    this.append(...nodes);
  }

  removeChild(node: FakeElement): void {
    const index = this.children.indexOf(node);
    if (index >= 0) {
      this.children.splice(index, 1);
      node.parentElement = null;
    }
  }

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
  }

  removeEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      return;
    }
    const index = listeners.indexOf(listener);
    if (index >= 0) {
      listeners.splice(index, 1);
    }
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = value;
  }

  getAttribute(name: string): string | null {
    return this.attributes[name] ?? null;
  }

  focus(): void {
    this.ownerDocument.activeElement = this;
  }

  dispatch(
    type: string,
    options: { readonly key?: string; readonly repeat?: boolean } = {},
  ): FakeEvent {
    let defaultPrevented = false;
    let propagationStopped = false;
    const event: FakeEvent = {
      type,
      target: this,
      currentTarget: this,
      key: options.key ?? "",
      repeat: options.repeat ?? false,
      get defaultPrevented(): boolean {
        return defaultPrevented;
      },
      get propagationStopped(): boolean {
        return propagationStopped;
      },
      preventDefault(): void {
        defaultPrevented = true;
      },
      stopPropagation(): void {
        propagationStopped = true;
      },
    };
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
    return event;
  }
}

class FakeDocument {
  readonly body: FakeElement;

  activeElement: FakeElement | null = null;

  constructor() {
    this.body = new FakeElement("BODY", this);
  }

  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }

  querySelector(): FakeElement | null {
    return null;
  }
}

interface RpcCall {
  readonly method: string;
  readonly params: Readonly<Record<string, unknown>>;
}

class FakeRuleBackend implements RemoveRuleRpc {
  readonly calls: RpcCall[] = [];

  readonly bySession = new Map<string, ApprovalRuleLike[]>();

  failNext: unknown = null;

  seed(sessionId: string, rules: readonly ApprovalRuleLike[]): void {
    this.bySession.set(sessionId, [...rules]);
  }

  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown> {
    this.calls.push({ method, params: { ...params } });
    if (this.failNext !== null) {
      const error = this.failNext;
      this.failNext = null;
      return Promise.reject(error);
    }
    const sessionId = String(params["session_id"] ?? "");
    const ruleId = String(params["rule_id"] ?? "");
    const rows = this.bySession.get(sessionId) ?? [];
    const index = rows.findIndex((row) => row.id === ruleId);
    if (index < 0) {
      return Promise.resolve({ rule_id: ruleId, removed: false });
    }
    rows.splice(index, 1);
    return Promise.resolve({
      rule_id: ruleId,
      session_id: sessionId,
      removed: true,
    });
  }
}

function asRoot(element: FakeElement): HTMLElement {
  return element as unknown as HTMLElement;
}

function descendants(element: FakeElement): FakeElement[] {
  const found: FakeElement[] = [];
  for (const child of element.children) {
    found.push(child, ...descendants(child));
  }
  return found;
}

function hasClass(element: FakeElement, name: string): boolean {
  return element.className.split(/\s+/).includes(name);
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) => hasClass(node, name));
}

function rows(root: FakeElement): FakeElement[] {
  return byClass(root, "approval-rule");
}

function removeButtons(root: FakeElement): FakeElement[] {
  return byClass(root, "approval-rule-remove");
}

function ruleRow(root: FakeElement, ruleId: string): FakeElement | undefined {
  return rows(root).find((row) => row.dataset.ruleId === ruleId);
}

function removeButton(
  root: FakeElement,
  ruleId: string,
): FakeElement | undefined {
  return removeButtons(root).find(
    (button) => button.dataset.ruleId === ruleId,
  );
}

function rule(
  id: string,
  effect: "allow" | "deny",
  scope: string,
): ApprovalRuleLike {
  return { id, effect, scope, sessionId: SESSION_A };
}

const SESSION_A = "ses_w25_a";
const ALLOW = rule("rule_allow", "allow", "git status");
const DENY = rule("rule_deny", "deny", "rm -rf build");

async function settle(): Promise<void> {
  for (let turn = 0; turn < 20; turn += 1) {
    await Promise.resolve();
  }
}

function prepare(): {
  readonly document: FakeDocument;
  readonly root: FakeElement;
  readonly backend: FakeRuleBackend;
  readonly view: ApprovalRulesView;
  readonly presenter: ApprovalRulesPresenter;
} {
  const document = new FakeDocument();
  const root = document.createElement("div");
  document.body.append(root);
  const backend = new FakeRuleBackend();
  backend.seed(SESSION_A, [DENY, ALLOW]);

  let presenter: ApprovalRulesPresenter;
  const view = new ApprovalRulesView({
    root: asRoot(root),
    onRemove: (sessionId, ruleId) => presenter.removeRule(sessionId, ruleId),
  });
  presenter = new ApprovalRulesPresenter({
    rpc: backend,
    view,
    sessionId: SESSION_A,
    rules: backend.bySession.get(SESSION_A) ?? [],
  });
  view.renderRules(SESSION_A, backend.bySession.get(SESSION_A) ?? []);
  return { document, root, backend, view, presenter };
}

describe("W25 scoped approval rules under the card", () => {
  it("shows Allow and Deny with scope, stable order, and accessible buttons", () => {
    const document = new FakeDocument();
    const root = document.createElement("div");
    document.body.append(root);
    const view = new ApprovalRulesView(asRoot(root));

    // The input order is reversed: the view must sort scope/effect/id.
    view.renderRules(SESSION_A, [DENY, ALLOW]);

    expect(byClass(root, "approval-rules-view")).toHaveLength(1);
    expect(rows(root).map((row) => row.dataset.ruleId)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);
    expect(root.dataset.sessionId).toBe(SESSION_A);
    expect(root.dataset.rules).toBe("2");

    const allowRow = ruleRow(root, "rule_allow");
    const denyRow = ruleRow(root, "rule_deny");
    expect(allowRow?.dataset.effect).toBe("allow");
    expect(allowRow?.dataset.scope).toBe("git status");
    expect(allowRow?.textContent).toContain("Allow");
    expect(allowRow?.textContent).toContain("git status");
    expect(allowRow?.textContent).toContain("rule_allow");
    expect(denyRow?.dataset.effect).toBe("deny");
    expect(denyRow?.textContent).toContain("Deny");
    expect(denyRow?.textContent).toContain("rm -rf build");
    expect(hasClass(allowRow!, "approval-rule--allow")).toBe(true);
    expect(hasClass(denyRow!, "approval-rule--deny")).toBe(true);

    const allowButton = removeButton(root, "rule_allow");
    const denyButton = removeButton(root, "rule_deny");
    expect(allowButton?.tabIndex).toBe(0);
    expect(denyButton?.tabIndex).toBe(0);
    expect(allowButton?.getAttribute("aria-label")).toContain("Allow");
    expect(allowButton?.getAttribute("aria-label")).toContain("git status");
    expect(denyButton?.getAttribute("aria-label")).toContain("Deny");
    expect(denyButton?.getAttribute("aria-label")).toContain("rm -rf build");
    expect(allowButton?.type).toBe("button");

    // Focus enters the list through the real buttons, never through the rows.
    allowButton?.focus();
    expect(view.focusedRuleId()).toBe("rule_allow");
    denyButton?.focus();
    expect(view.focusedRuleId()).toBe("rule_deny");
  });

  it("deletes only the focused row with Enter and moves focus to the next row", async () => {
    const { document, root, backend, view, presenter } = prepare();

    expect(rows(root).map((row) => row.dataset.ruleId)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);

    removeButton(root, "rule_deny")?.focus();
    const enter = removeButton(root, "rule_deny")?.dispatch("keydown", {
      key: "Enter",
    });
    expect(enter?.defaultPrevented).toBe(true);
    await settle();

    expect(backend.calls).toEqual([
      {
        method: APPROVAL_REMOVE_RULE_METHOD,
        params: {
          session_id: SESSION_A,
          rule_id: "rule_deny",
        },
      },
    ]);
    expect(presenter.ruleIds()).toEqual(["rule_allow"]);
    expect(rows(root).map((row) => row.dataset.ruleId)).toEqual([
      "rule_allow",
    ]);
    expect(view.focusedRuleId()).toBe("rule_allow");
    expect(document.activeElement?.dataset.ruleId).toBe("rule_allow");
    expect(document.activeElement?.className).toContain("approval-rule");

    // The second Enter removes the remaining row; focus returns to the heading.
    removeButton(root, "rule_allow")?.focus();
    removeButton(root, "rule_allow")?.dispatch("keydown", { key: " " });
    await settle();

    expect(backend.calls.map((call) => call.params["rule_id"])).toEqual([
      "rule_deny",
      "rule_allow",
    ]);
    expect(rows(root)).toHaveLength(0);
    expect(view.focusedRuleId()).toBeNull();
    expect(document.activeElement).toBe(
      byClass(root, "approval-rules-heading")[0],
    );
    expect(hasClass(document.activeElement!, "approval-rules-heading")).toBe(
      true,
    );
  });

  it("sorts by scope, then effect, then id", () => {
    const ordered = sortApprovalRules([
      rule("rule_b", "deny", "same scope"),
      rule("rule_z", "allow", "same scope"),
      rule("rule_a", "allow", "same scope"),
      rule("rule_c", "allow", "alpha"),
    ]);

    expect(ordered.map((row) => row.id)).toEqual([
      "rule_c",
      "rule_a",
      "rule_z",
      "rule_b",
    ]);
  });

  it("keeps the same row focused across an unrelated refresh", () => {
    const document = new FakeDocument();
    const root = document.createElement("div");
    document.body.append(root);
    const view = new ApprovalRulesView(asRoot(root));
    const extra = rule("rule_extra", "allow", "git diff");

    view.renderRules(SESSION_A, [DENY, ALLOW]);
    removeButton(root, "rule_deny")?.focus();

    view.renderRules(SESSION_A, [DENY, ALLOW, extra]);

    expect(rows(root).map((row) => row.dataset.ruleId)).toEqual([
      "rule_extra",
      "rule_allow",
      "rule_deny",
    ]);
    expect(view.focusedRuleId()).toBe("rule_deny");
    expect(document.activeElement?.dataset.ruleId).toBe("rule_deny");
  });

  it("keeps the row and focus when the server refuses the deletion", async () => {
    const { document, root, backend, view, presenter } = prepare();
    backend.failNext = {
      code: 2003,
      message: "approval rule is not removable",
      data: { details: { reason: "rule-scope" } },
    };

    removeButton(root, "rule_deny")?.focus();
    removeButton(root, "rule_deny")?.dispatch("keydown", { key: "Enter" });
    await settle();

    expect(backend.calls).toHaveLength(1);
    expect(rows(root).map((row) => row.dataset.ruleId)).toEqual([
      "rule_allow",
      "rule_deny",
    ]);
    expect(view.focusedRuleId()).toBe("rule_deny");
    expect(document.activeElement?.dataset.ruleId).toBe("rule_deny");
    expect(presenter.lastDiagnostic).toMatchObject({
      code: 2003,
      reason: "rule-scope",
      sessionId: SESSION_A,
      ruleId: "rule_deny",
    });
    expect(backend.bySession.get(SESSION_A)?.map((row) => row.id)).toEqual([
      "rule_deny",
      "rule_allow",
    ]);
  });

  it("shows a visible diagnostic when a local handler rejects", async () => {
    const document = new FakeDocument();
    const root = document.createElement("div");
    document.body.append(root);
    const view = new ApprovalRulesView({
      root: asRoot(root),
      onRemove: () => {
        throw new Error("rule is locked");
      },
    });
    view.renderRules(SESSION_A, [ALLOW, DENY]);

    removeButton(root, "rule_deny")?.focus();
    removeButton(root, "rule_deny")?.dispatch("keydown", { key: "Enter" });
    await settle();

    expect(rows(root)).toHaveLength(2);
    expect(view.lastError).toBeInstanceOf(Error);
    expect(view.focusedRuleId()).toBe("rule_deny");
    const alert = byClass(root, "approval-rules-error")[0];
    expect(alert?.getAttribute("role")).toBe("alert");
    expect(alert?.textContent).toContain("rule is locked");
  });
});
