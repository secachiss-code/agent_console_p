/**
 * Scoped approval rules shown below the approval card.
 *
 * The view renders the confirmed Allow/Deny rules of exactly one session.
 * Ordering is deterministic: scope, then effect (Allow before Deny), then the
 * stable rule id. Every row names its effect and scope, and owns one real
 * button whose accessible name contains the same pair. Tab reaches every
 * button; Enter/Space activates only the button that has focus.
 *
 * Removal itself belongs to W22 (`ApprovalRulesPresenter.removeRule`). The view
 * never guesses that a row disappeared: it calls the supplied handler and
 * waits for the owner to render the confirmed list. Focus is preserved across
 * such a refresh. When the focused row is gone, focus moves to the next visible
 * row or, for an empty list, to the list heading.
 *
 * Rendering is O(N) in the number of rules; sorting keeps O(N) rows.
 */

import type { ApprovalRuleLike } from "../presenters/approval_rules_presenter";

/** One scoped rule accepted by the W25 list. */
export type ApprovalRuleView = ApprovalRuleLike;

/** The confirmed removal entry point, usually `presenter.removeRule`. */
export type ApprovalRuleRemoveHandler = (
  sessionId: string,
  ruleId: string,
) => unknown;

/** The W22 surface used when a button asks for the confirmed deletion. */
export interface ApprovalRulePresenterLike {
  removeRule?(sessionId: string, ruleId: string): unknown;
  deleteRule?(sessionId: string, ruleId: string): unknown;
  remove?(sessionId: string, ruleId: string): unknown;
}

export interface ApprovalRulesViewOptions {
  readonly root?: HTMLElement | null;
  readonly document?: Document | null;
  readonly sessionId?: string | null;
  readonly rules?: readonly ApprovalRuleView[];
  readonly onRemove?: ApprovalRuleRemoveHandler | null;
  readonly onDelete?: ApprovalRuleRemoveHandler | null;
  readonly removeRule?: ApprovalRuleRemoveHandler | null;
  readonly presenter?: ApprovalRulePresenterLike | null;
  readonly headingText?: string;
  readonly emptyText?: string;
}

interface NormalizedRule {
  /** Stable id used by W22, or null when the fixture omitted it. */
  readonly id: string | null;
  /** Local key that stays unique even for an invalid fixture row. */
  readonly key: string;
  readonly effect: string;
  readonly effectLabel: string;
  readonly scope: string;
  readonly raw: ApprovalRuleView;
}

interface RenderedRule {
  readonly rule: NormalizedRule;
  readonly row: HTMLElement;
  readonly button: HTMLElement;
}

type FocusSnapshot =
  | { readonly kind: "row"; readonly ruleId: string }
  | { readonly kind: "heading" }
  | { readonly kind: "root" };

type FocusTarget =
  | { readonly kind: "row"; readonly ruleId: string }
  | { readonly kind: "heading" };

const DEFAULT_HEADING = "Session approval rules";
const DEFAULT_EMPTY = "No scoped Allow or Deny rules for this session.";
const EFFECT_ORDER: Readonly<Record<string, number>> = {
  allow: 0,
  deny: 1,
};
const RULE_EFFECT_FIELDS = ["effect", "decision", "behavior"] as const;
const RULE_ID_FIELDS = ["id", "ruleId", "rule_id"] as const;
const RULE_SCOPE_FIELDS = [
  "scope",
  "commandPrefix",
  "command_prefix",
  "toolName",
  "tool_name",
  "riskTag",
  "risk_tag",
] as const;

let nextViewId = 1;

/**
 * Render the scoped rules of one session into an explicit root or into
 * `#approval-rules`/`[data-approval-rules]`.
 */
export function renderRules(
  sessionId: string,
  rules: readonly ApprovalRuleView[],
  target?: HTMLElement | ApprovalRulesViewOptions | null,
): void {
  sharedView(target).renderRules(sessionId, rules);
}

/** Alias used by callers that name the whole panel after its contents. */
export function renderApprovalRules(
  sessionId: string,
  rules: readonly ApprovalRuleView[],
  target?: HTMLElement | ApprovalRulesViewOptions | null,
): void {
  renderRules(sessionId, rules, target);
}

/** Return the rules in the exact order the list paints them. */
export function sortApprovalRules(
  rules: readonly ApprovalRuleView[],
): readonly ApprovalRuleView[] {
  return normalizeRules(rules).map((rule) => rule.raw);
}

/**
 * Interactive scoped-rules panel bound to one root.
 *
 * A view can be constructed from a root element or an options object. The
 * optional handler is the only way a button can remove something; without one
 * the view performs a local-only removal, which keeps it useful for a static
 * fixture and for keyboard tests that do not mount the daemon.
 */
export class ApprovalRulesView {
  private readonly rootValue: HTMLElement;

  private readonly documentValue: Document;

  private readonly headingId: string;

  private sessionIdValue: string | null = null;

  private rowsValue: readonly NormalizedRule[] = [];

  private readonly renderedByKey = new Map<string, RenderedRule>();

  private readonly renderedById = new Map<string, RenderedRule>();

  private readonly pendingRemovals = new Set<string>();

  private removeHandlerValue: ApprovalRuleRemoveHandler | null = null;

  private headingTextValue: string;

  private emptyTextValue: string;

  private headingValue: HTMLElement | null = null;

  private sectionValue: HTMLElement | null = null;

  private errorValue: unknown = null;

  private errorNodeValue: HTMLElement | null = null;

  private lastRemovedRuleIdValue: string | null = null;

  private focusedKeyValue: string | null = null;

  private headingFocusedValue = false;

  private pendingFocusValue: string | null | undefined = undefined;

  constructor(root: HTMLElement, options?: ApprovalRulesViewOptions);
  constructor(options: ApprovalRulesViewOptions);
  constructor(
    rootOrOptions: HTMLElement | ApprovalRulesViewOptions,
    options: ApprovalRulesViewOptions = {},
  ) {
    const config = isElementLike(rootOrOptions) ? options : rootOrOptions;
    const root = isElementLike(rootOrOptions)
      ? rootOrOptions
      : config.root ?? defaultRoot();
    const owner = config.document ?? root.ownerDocument;
    if (!isDocumentLike(owner)) {
      throw new TypeError("Approval rules root must belong to a document");
    }

    this.rootValue = root;
    this.documentValue = owner;
    this.headingId = `approval-rules-heading-${nextViewId}`;
    nextViewId += 1;
    this.headingTextValue = config.headingText ?? DEFAULT_HEADING;
    this.emptyTextValue = config.emptyText ?? DEFAULT_EMPTY;
    this.removeHandlerValue = removeHandlerFrom(config);

    const initialSession = textOf(config.sessionId);
    if (initialSession !== null && config.rules !== undefined) {
      this.renderRules(initialSession, config.rules);
    }
  }

  /** The root that owns all rendered rows. */
  get root(): HTMLElement {
    return this.rootValue;
  }

  /** The session currently rendered, or null before the first render. */
  get sessionId(): string | null {
    return this.sessionIdValue;
  }

  /** Rules exactly as the last render received them. */
  get rules(): readonly ApprovalRuleView[] {
    return this.rowsValue.map((rule) => rule.raw);
  }

  /** Rules in their visual order, including the normalized metadata. */
  get orderedRules(): readonly ApprovalRuleView[] {
    return this.rowsValue.map((rule) => rule.raw);
  }

  get lastError(): unknown {
    return this.errorValue;
  }

  get lastRemovedRuleId(): string | null {
    return this.lastRemovedRuleIdValue;
  }

  /** Replace the handler used by the remove buttons. */
  setRemoveHandler(handler: ApprovalRuleRemoveHandler | null): void {
    this.removeHandlerValue = handler;
  }

  /** Use the W22 presenter as the confirmed-removal owner. */
  usePresenter(presenter: ApprovalRulePresenterLike | null): void {
    this.removeHandlerValue = removeHandlerFrom({ presenter });
  }

  /** Alias for code that calls the panel an "open" operation. */
  open(
    sessionId: string,
    rules: readonly ApprovalRuleView[],
  ): void {
    this.renderRules(sessionId, rules);
  }

  /** Alias for callers that spell the operation `showRules`. */
  showRules(
    sessionId: string,
    rules: readonly ApprovalRuleView[],
  ): void {
    this.renderRules(sessionId, rules);
  }

  /** Alias used by presenters that treat every panel as a renderer. */
  render(
    sessionId: string,
    rules: readonly ApprovalRuleView[],
  ): void {
    this.renderRules(sessionId, rules);
  }

  /**
   * Render one session's scoped rules.
   *
   * The previous focus is captured before the DOM is replaced. If the exact
   * row still exists it keeps focus; if it vanished, the next row in visual
   * order (or the heading) receives focus. A first render never steals focus.
   */
  renderRules(
    sessionId: string,
    rules: readonly ApprovalRuleView[],
  ): void {
    const safeSession = requiredText(sessionId, "sessionId");
    const previous = this.captureFocus();
    const previousOrder = this.rowsValue.map((rule) => rule.key);
    const explicit = this.pendingFocusValue;
    this.pendingFocusValue = undefined;

    this.sessionIdValue = safeSession;
    this.rowsValue = normalizeRules(rules);
    this.errorValue = null;
    this.paint(safeSession, this.rowsValue);

    const target = this.resolveFocus(previous, previousOrder, explicit);
    if (target !== null) {
      this.applyFocus(target);
    }
  }

  /** The rule id that currently owns focus, or null. */
  focusedRuleId(): string | null {
    const active = this.activeElement();
    if (active !== null) {
      const found = this.ruleIdForNode(active);
      if (found !== undefined) {
        return found;
      }
      return null;
    }
    return this.renderedByKey.get(this.focusedKeyValue ?? "")?.rule.id ?? null;
  }

  /**
   * Move focus to one row, or to the heading when `ruleId` is null.
   *
   * A row that is not rendered yet is remembered for the next refresh. This is
   * what lets W22 request the next row while a render is still settling.
   */
  focusRule(ruleId: string | null): void {
    if (ruleId === null) {
      this.pendingFocusValue = null;
      this.applyFocus({ kind: "heading" });
      return;
    }
    const rendered = this.renderedById.get(ruleId);
    if (rendered === undefined) {
      this.pendingFocusValue = ruleId;
      return;
    }
    this.pendingFocusValue = undefined;
    this.applyFocus({ kind: "row", ruleId });
  }

  /** Focus the visible heading, or remember that request for the next render. */
  focusHeading(): void {
    this.focusRule(null);
  }

  /** Remove the diagnostic paragraph without touching the rows. */
  clearDiagnostic(): void {
    this.errorValue = null;
    const node = this.errorNodeValue;
    if (node !== null && node.parentElement !== null) {
      node.parentElement.removeChild(node);
    }
    this.errorNodeValue = null;
  }

  /**
   * Ask the owner to remove one rule.
   *
   * This is the keyboard and pointer action behind every remove button. It
   * returns only after the owner answered, so a double activation of the same
   * button joins the pending gesture.
   */
  removeRule(ruleId: string): Promise<void> {
    return this.activateRemoval(requiredText(ruleId, "ruleId"));
  }

  /** Alias matching the button wording. */
  deleteRule(ruleId: string): Promise<void> {
    return this.removeRule(ruleId);
  }

  /** Alias matching the presenter wording. */
  remove(ruleId: string): Promise<void> {
    return this.removeRule(ruleId);
  }

  private paint(sessionId: string, rules: readonly NormalizedRule[]): void {
    const owner = this.documentValue;
    const root = this.rootValue;

    this.renderedByKey.clear();
    this.renderedById.clear();
    this.headingValue = null;
    this.errorNodeValue = null;

    const section = owner.createElement("section");
    section.className = "approval-rules-view";
    section.dataset.sessionId = sessionId;
    section.dataset.rules = String(rules.length);
    section.setAttribute("role", "region");
    section.setAttribute("aria-labelledby", this.headingId);

    const heading = owner.createElement("h2");
    heading.className = "approval-rules-heading";
    heading.id = this.headingId;
    heading.tabIndex = -1;
    heading.dataset.role = "approval-rules-heading";
    heading.textContent = rules.length === 0
      ? this.headingTextValue
      : `${this.headingTextValue} (${rules.length})`;
    section.append(heading);
    this.headingValue = heading;

    const list = owner.createElement("ul");
    list.className = "approval-rules-list";
    list.setAttribute("role", "list");
    if (rules.length === 0) {
      const empty = owner.createElement("p");
      empty.className = "approval-rules-empty";
      empty.textContent = this.emptyTextValue;
      section.append(empty);
    } else {
      for (const rule of rules) {
        const rendered = this.ruleNode(owner, sessionId, rule);
        list.append(rendered.row);
        this.renderedByKey.set(rule.key, rendered);
        if (rule.id !== null && !this.renderedById.has(rule.id)) {
          this.renderedById.set(rule.id, rendered);
        }
      }
      section.append(list);
    }

    section.dataset.effects = [...new Set(rules.map((rule) => rule.effect))]
      .filter((effect) => effect.length > 0)
      .join(",");
    root.replaceChildren(section);
    root.dataset.view = "approval-rules";
    root.dataset.sessionId = sessionId;
    root.dataset.rules = String(rules.length);
    this.sectionValue = section;
  }

  private ruleNode(
    owner: Document,
    sessionId: string,
    rule: NormalizedRule,
  ): RenderedRule {
    const row = owner.createElement("li");
    row.className = `approval-rule approval-rule--${effectClass(rule.effect)}`;
    row.tabIndex = -1;
    row.dataset.effect = rule.effect;
    row.dataset.scope = rule.scope;
    row.dataset.ruleKey = rule.key;
    row.dataset.sessionId = sessionId;
    row.setAttribute("role", "listitem");
    row.setAttribute(
      "aria-label",
      `${rule.effectLabel} rule for ${rule.scope}`,
    );
    if (rule.id !== null) {
      row.dataset.ruleId = rule.id;
    }

    const effect = owner.createElement("span");
    effect.className = `approval-rule-effect approval-rule-effect--${effectClass(rule.effect)}`;
    effect.dataset.effect = rule.effect;
    effect.textContent = rule.effectLabel;

    const scope = owner.createElement("code");
    scope.className = "approval-rule-scope";
    scope.dataset.scope = rule.scope;
    scope.textContent = rule.scope;

    const id = owner.createElement("code");
    id.className = "approval-rule-id";
    if (rule.id !== null) {
      id.dataset.ruleId = rule.id;
      id.textContent = rule.id;
    }

    const button = owner.createElement("button");
    button.className = "approval-rule-remove";
    button.type = "button";
    button.tabIndex = 0;
    button.dataset.action = "remove";
    button.dataset.ruleKey = rule.key;
    button.dataset.sessionId = sessionId;
    if (rule.id !== null) {
      button.dataset.ruleId = rule.id;
    }
    button.setAttribute(
      "aria-label",
      rule.id === null
        ? `Remove ${rule.effectLabel} rule for ${rule.scope}`
        : `Remove ${rule.effectLabel} rule for ${rule.scope} (${rule.id})`,
    );
    button.textContent = "Remove";

    if (rule.id === null) {
      button.disabled = true;
      button.tabIndex = -1;
      button.setAttribute("aria-disabled", "true");
    } else {
      const ruleId = rule.id;
      button.addEventListener("click", (event) => {
        event.preventDefault();
        void this.activateRemoval(ruleId);
      });
      button.addEventListener("keydown", (event) => {
        const key = (event as KeyboardEvent).key;
        if (key !== "Enter" && key !== " " && key !== "Spacebar") {
          return;
        }
        event.preventDefault();
        event.stopPropagation?.();
        if (event.repeat === true) {
          return;
        }
        void this.activateRemoval(ruleId);
      });
    }

    row.append(effect, scope, id, button);
    return { rule, row, button };
  }

  private async activateRemoval(ruleId: string): Promise<void> {
    const sessionId = this.sessionIdValue;
    if (sessionId === null) {
      return;
    }
    const key = pendingKey(sessionId, ruleId);
    if (this.pendingRemovals.has(key)) {
      return;
    }
    this.pendingRemovals.add(key);
    this.paintPending(ruleId, true);
    this.errorValue = null;
    try {
      const handler = this.removeHandlerValue;
      if (handler === null) {
        this.removeLocally(sessionId, ruleId);
        return;
      }
      const result = await handler(sessionId, ruleId);
      if (isConfirmedRemoval(result)) {
        this.removeLocally(sessionId, ruleId);
      } else if (isRefusedRemoval(result)) {
        this.showDiagnostic(result);
      }
    } catch (error) {
      this.errorValue = error;
      this.showDiagnostic(error);
    } finally {
      this.pendingRemovals.delete(key);
      this.paintPending(ruleId, false);
    }
  }

  private removeLocally(sessionId: string, ruleId: string): void {
    const index = this.rowsValue.findIndex((rule) => rule.id === ruleId);
    if (index < 0) {
      return;
    }
    const remaining = this.rowsValue.filter((rule) => rule.id !== ruleId);
    const next = remaining[Math.min(index, remaining.length - 1)] ?? null;
    this.lastRemovedRuleIdValue = ruleId;
    this.pendingFocusValue = next === null ? null : next.id;
    this.renderRules(
      sessionId,
      remaining.map((rule) => rule.raw),
    );
  }

  private paintPending(ruleId: string, pending: boolean): void {
    const rendered = this.renderedById.get(ruleId);
    if (rendered === undefined) {
      return;
    }
    rendered.row.dataset.pending = pending ? "true" : "false";
    rendered.button.dataset.pending = pending ? "true" : "false";
    rendered.button.setAttribute("aria-busy", pending ? "true" : "false");
  }

  private showDiagnostic(error: unknown): void {
    const section = this.sectionValue;
    if (section === null) {
      return;
    }
    let node = this.errorNodeValue;
    if (node === null || node.parentElement !== section) {
      node = this.documentValue.createElement("p");
      node.className = "approval-rules-error";
      node.setAttribute("role", "alert");
      section.append(node);
      this.errorNodeValue = node;
    }
    node.textContent = messageOf(error);
  }

  private captureFocus(): FocusSnapshot | null {
    const active = this.activeElement();
    if (active === null) {
      if (this.headingFocusedValue) {
        return { kind: "heading" };
      }
      if (this.focusedKeyValue !== null) {
        const rendered = this.renderedByKey.get(this.focusedKeyValue);
        if (rendered?.rule.id !== null && rendered?.rule.id !== undefined) {
          return { kind: "row", ruleId: rendered.rule.id };
        }
        return { kind: "root" };
      }
      return null;
    }

    let node: Node | null = active;
    while (node !== null) {
      if (node === this.rootValue) {
        return this.headingFocusedValue
          ? { kind: "heading" }
          : { kind: "root" };
      }
      if (node === this.headingValue) {
        return { kind: "heading" };
      }
      const id = ruleIdOfNode(node);
      if (id !== null) {
        return { kind: "row", ruleId: id };
      }
      node = parentOf(node);
    }
    return null;
  }

  private resolveFocus(
    previous: FocusSnapshot | null,
    previousOrder: readonly string[],
    explicit: string | null | undefined,
  ): FocusTarget | null {
    if (explicit !== undefined) {
      if (explicit === null) {
        return { kind: "heading" };
      }
      if (this.renderedById.has(explicit)) {
        return { kind: "row", ruleId: explicit };
      }
      return { kind: "heading" };
    }
    if (previous === null) {
      return null;
    }
    if (previous.kind === "heading") {
      return { kind: "heading" };
    }
    if (previous.kind === "root") {
      return null;
    }

    if (this.renderedById.has(previous.ruleId)) {
      return { kind: "row", ruleId: previous.ruleId };
    }
    const previousIndex = previousOrder.indexOf(previous.ruleId);
    const fallbackIndex = previousIndex < 0
      ? 0
      : Math.min(previousIndex, this.rowsValue.length - 1);
    const next = this.rowsValue[fallbackIndex];
    if (next === undefined || next.id === null) {
      return { kind: "heading" };
    }
    return { kind: "row", ruleId: next.id };
  }

  private applyFocus(target: FocusTarget): void {
    if (target.kind === "heading") {
      this.headingFocusedValue = true;
      this.focusedKeyValue = null;
      const heading = this.headingValue;
      if (heading !== null) {
        focusElement(heading);
      }
      return;
    }

    const rendered = this.renderedById.get(target.ruleId);
    if (rendered === undefined) {
      this.headingFocusedValue = true;
      this.focusedKeyValue = null;
      const heading = this.headingValue;
      if (heading !== null) {
        focusElement(heading);
      }
      return;
    }
    this.headingFocusedValue = false;
    this.focusedKeyValue = rendered.rule.key;
    focusElement(rendered.row);
  }

  private activeElement(): Element | null {
    const document = this.documentValue as Document & {
      readonly activeElement?: Element | null;
    };
    return document.activeElement ?? null;
  }

  private ruleIdForNode(node: Node): string | null | undefined {
    let current: Node | null = node;
    while (current !== null) {
      if (current === this.rootValue) {
        return undefined;
      }
      if (current === this.headingValue) {
        return undefined;
      }
      const id = ruleIdOfNode(current);
      if (id !== null) {
        return id;
      }
      if (current === this.sectionValue) {
        return undefined;
      }
      current = parentOf(current);
    }
    return undefined;
  }
}

/** Alias for callers that use a list-specific class name. */
export { ApprovalRulesView as ApprovalRulesListView };

const sharedViews = new WeakMap<HTMLElement, ApprovalRulesView>();

function sharedView(
  target?: HTMLElement | ApprovalRulesViewOptions | null,
): ApprovalRulesView {
  const config: ApprovalRulesViewOptions = isElementLike(target)
    ? { root: target }
    : target ?? {};
  const root = config.root ?? defaultRoot();
  const existing = sharedViews.get(root);
  if (existing !== undefined) {
    const handler = removeHandlerFrom(config);
    if (handler !== null) {
      existing.setRemoveHandler(handler);
    }
    return existing;
  }
  const view = new ApprovalRulesView({ ...config, root });
  sharedViews.set(root, view);
  return view;
}

function normalizeRules(
  rules: readonly ApprovalRuleView[],
): readonly NormalizedRule[] {
  const normalized: NormalizedRule[] = [];
  for (const [index, raw] of rules.entries()) {
    const id = firstText(raw, RULE_ID_FIELDS);
    const effect = (firstText(raw, RULE_EFFECT_FIELDS) ?? "")
      .trim()
      .toLowerCase();
    const scope = firstText(raw, RULE_SCOPE_FIELDS) ?? "session scope";
    normalized.push({
      id,
      key: id ?? `rule-${index + 1}`,
      effect,
      effectLabel: effectLabel(effect),
      scope,
      raw,
    });
  }
  normalized.sort(compareRules);
  return normalized;
}

function compareRules(left: NormalizedRule, right: NormalizedRule): number {
  const scope = compareText(left.scope, right.scope);
  if (scope !== 0) {
    return scope;
  }
  const leftEffect = EFFECT_ORDER[left.effect] ?? 2;
  const rightEffect = EFFECT_ORDER[right.effect] ?? 2;
  if (leftEffect !== rightEffect) {
    return leftEffect - rightEffect;
  }
  const effect = compareText(left.effect, right.effect);
  if (effect !== 0) {
    return effect;
  }
  const leftId = left.id ?? left.key;
  const rightId = right.id ?? right.key;
  return compareText(leftId, rightId);
}

function compareText(left: string, right: string): number {
  const primary = left.toLocaleLowerCase().localeCompare(
    right.toLocaleLowerCase(),
  );
  return primary !== 0 ? primary : left.localeCompare(right);
}

function effectLabel(effect: string): string {
  if (effect === "allow") {
    return "Allow";
  }
  if (effect === "deny") {
    return "Deny";
  }
  if (effect.length === 0) {
    return "Unknown";
  }
  return `${effect.charAt(0).toUpperCase()}${effect.slice(1)}`;
}

function effectClass(effect: string): string {
  return effect === "allow" || effect === "deny" ? effect : "other";
}

function ruleIdOfNode(node: Node): string | null {
  const dataset = (node as { readonly dataset?: Record<string, string> })
    .dataset;
  const id = dataset?.ruleId;
  return typeof id === "string" && id.length > 0 ? id : null;
}

function parentOf(node: Node): Node | null {
  return (node as { readonly parentElement?: Node | null }).parentElement ?? null;
}

function firstText(
  value: ApprovalRuleView,
  names: readonly string[],
): string | null {
  const record = value as Readonly<Record<string, unknown>>;
  for (const name of names) {
    const field = record[name];
    if (typeof field === "string" && field.length > 0) {
      return field;
    }
  }
  return null;
}

function removeHandlerFrom(
  config: ApprovalRulesViewOptions,
): ApprovalRuleRemoveHandler | null {
  const handler =
    config.onRemove ??
    config.onDelete ??
    config.removeRule;
  if (typeof handler === "function") {
    return handler;
  }
  const presenter = config.presenter;
  if (presenter === null || presenter === undefined) {
    return null;
  }
  if (typeof presenter.removeRule === "function") {
    return (sessionId, ruleId) => presenter.removeRule?.(sessionId, ruleId);
  }
  if (typeof presenter.deleteRule === "function") {
    return (sessionId, ruleId) => presenter.deleteRule?.(sessionId, ruleId);
  }
  if (typeof presenter.remove === "function") {
    return (sessionId, ruleId) => presenter.remove?.(sessionId, ruleId);
  }
  return null;
}

function isConfirmedRemoval(value: unknown): boolean {
  if (value === true) {
    return true;
  }
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Readonly<Record<string, unknown>>;
  return (
    record["removed"] === true ||
    record["deleted"] === true ||
    record["status"] === "removed"
  );
}

function isRefusedRemoval(value: unknown): boolean {
  if (value === false) {
    return true;
  }
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Readonly<Record<string, unknown>>;
  return (
    record["removed"] === false ||
    record["deleted"] === false ||
    record["status"] === "refused" ||
    record["status"] === "not-removed" ||
    record["error"] !== undefined
  );
}

function messageOf(error: unknown): string {
  if (typeof error === "string" && error.length > 0) {
    return error;
  }
  if (error instanceof Error && error.message.length > 0) {
    return error.message;
  }
  if (typeof error === "object" && error !== null) {
    const record = error as Readonly<Record<string, unknown>>;
    const message = record["message"] ?? record["detail"];
    if (typeof message === "string" && message.length > 0) {
      return message;
    }
  }
  return "The approval rule could not be removed.";
}

function focusElement(element: HTMLElement): void {
  const focus = (element as { focus?: (options?: FocusOptions) => void })
    .focus;
  if (typeof focus === "function") {
    focus.call(element, { preventScroll: true });
  }
}

function pendingKey(sessionId: string, ruleId: string): string {
  return `${sessionId}\u0000${ruleId}`;
}

function textOf(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function requiredText(value: string, name: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new TypeError(`${name} must be a non-empty string`);
  }
  return value;
}

function isElementLike(value: unknown): value is HTMLElement {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { append?: unknown }).append === "function" &&
    typeof (value as { replaceChildren?: unknown }).replaceChildren ===
      "function" &&
    "ownerDocument" in value
  );
}

function isDocumentLike(value: unknown): value is Document {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { createElement?: unknown }).createElement === "function"
  );
}

function defaultRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new TypeError("Approval rules root is required outside a document");
  }
  const found = document.querySelector<HTMLElement>(
    "#approval-rules, [data-approval-rules]",
  );
  if (found !== null) {
    return found;
  }
  const created = document.createElement("section");
  document.body.append(created);
  return created;
}

export default ApprovalRulesView;
