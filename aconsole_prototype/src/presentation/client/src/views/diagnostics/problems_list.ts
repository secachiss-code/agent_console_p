import type { FindingGroup, GroupsPage } from "../../contracts/finding_group";
import type { CheckStatus, FindingItem, FindingsPage } from "../../contracts/project_state";
import type { DiagnosticsFilters, DiagnosticsStore } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el, meter, worst } from "./dom";
import { clip, findings, MARKS, ruleTitle, SEVERITY } from "./labels";

const GROUPS = 50;
/** A result this small opens whole: every group shows its places at once. */
const OPEN_ALL = 20;
const ITEMS = 50;

/** Asks for a fix of the findings a group or the filters choose. */
export type FixGroup = (extra: Partial<DiagnosticsFilters>, count: number, title: string) => void;

interface Level {
  readonly kind: "check" | "rule" | "file" | "items";
  readonly extra: Partial<DiagnosticsFilters>;
}

/**
 * The working list: groups that open on demand, then the places of the findings.
 *
 * «По типу» opens a check into its rules and a rule into its places; «По
 * файлам» a file into its places; «По анализатору» every enabled check, also
 * those without findings. Groups and places load page by page.
 */
export class ProblemsList {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private request = 0;
  private open = new Set<string>();
  private closed = new Set<string>();
  private small = false;
  private readonly gate = gateKey("problems");
  private checks: readonly CheckStatus[] = [];

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, private readonly fix: FixGroup,
    private readonly say: (text: string) => void,
  ) {
    this.doc = doc;
    this.element = el(doc, "div", "diag-list");
    this.element.setAttribute("role", "tree");
    this.element.tabIndex = -1;
    this.element.setAttribute("aria-label", "Замечания по группам");
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
  }

  /** Draw the list again; open groups stay open when they still exist. */
  async reload(): Promise<void> {
    const request = ++this.request;
    const by = this.store.groupBy;
    const first: Level = { kind: by === "file" ? "file" : "check", extra: {} };
    const host = el(this.doc, "div", "diag-groups");
    try {
      await this.fill(host, first, request, 1);
    } catch (error) {
      if (request === this.request) {
        this.say(messageOf(error));
        const retry = button(this.doc, "Повторить загрузку", () => { void this.reload(); }, "diag-more");
        this.element.querySelector(".diag-retry")?.remove();
        retry.classList.add("diag-retry");
        this.element.prepend(retry);
      }
      return;
    }
    if (request !== this.request) return;
    afterPress(this.doc, this.gate, () => {
      if (request !== this.request) return;
      const focused = this.doc.activeElement instanceof HTMLElement
        && this.element.contains(this.doc.activeElement) ? this.doc.activeElement.dataset.key : undefined;
      const previous = Array.from(this.element.querySelectorAll(".diag-item-open"));
      const position = previous.indexOf(this.doc.activeElement as Element);
      const offset = this.element.scrollTop;
      this.element.replaceChildren(host);
      this.element.scrollTop = offset;
      const firstGroup = host.querySelector(".diag-group");
      const complete = !host.querySelector(".diag-more, [aria-expanded=false]");
      if (this.store.selected && !host.querySelector("[aria-current=true]") && (!firstGroup || complete)) {
        this.store.select(null);
      }
      if (focused) {
        const rows = this.element.querySelectorAll<HTMLElement>(".diag-item-open");
        const match = this.element.querySelector<HTMLElement>(`[data-key="${CSS.escape(focused)}"]`);
        const target = match ?? rows[Math.min(position, rows.length - 1)] ?? this.element;
        target.focus({ preventScroll: Boolean(match) });
      }
    });
  }

  private async fill(host: HTMLElement, level: Level, request: number, depth: number,
    cursor = ""): Promise<void> {
    if (level.kind === "items") {
      await this.items(host, level.extra, request, cursor);
      return;
    }
    const page = await this.client.request("analysis.groups", {
      session_id: this.sessionId, ...this.params(level.extra), group_by: level.kind,
      limit: GROUPS, cursor,
    } as unknown as Record<string, JsonValue>) as GroupsPage;
    if (request !== this.request) return;
    if (depth === 1 && !cursor) this.small = page.total <= OPEN_ALL;
    let items = [...page.items];
    if (level.kind === "check" && this.store.groupBy === "check" && !cursor) {
      items = this.withEmptyChecks(items, level.extra);
    }
    const max = Math.max(1, ...items.map((item) => item.count));
    const rows = await Promise.all(items.map((group) => this.groupRow(group, level, max, request, depth)));
    host.append(...rows);
    if (!cursor && items.length === 0) host.append(el(this.doc, "p", "diag-empty", this.emptyText()));
    if (page.next_cursor) {
      const more = button(this.doc, `Показать ещё (${findingsLeft(page, items.length)})`, () => {
        more.remove();
        void this.fill(host, level, this.request, depth, page.next_cursor ?? "");
      }, "diag-more");
      host.append(more);
    }
  }

  private async groupRow(group: FindingGroup, level: Level, max: number, request: number,
    depth: number): Promise<HTMLElement> {
    const doc = this.doc;
    const key = `${this.store.groupBy}:${level.kind}:${group.key}`;
    const row = el(doc, "div", "diag-group");
    row.dataset.kind = level.kind;
    row.dataset.severity = worst(group.errors, group.warnings);
    const next = this.child(group, level);
    const head = el(doc, "div", "diag-group-head");
    const toggle = button(doc, "", () => { void flip(); }, "diag-group-toggle");
    toggle.dataset.key = key;
    toggle.setAttribute("role", "treeitem");
    toggle.setAttribute("aria-level", String(depth));
    const title = this.title(group, level);
    toggle.append(el(doc, "span", "diag-chevron"), el(doc, "span", "diag-group-title", title.main));
    if (title.code) toggle.append(el(doc, "code", "diag-code", title.code));
    toggle.append(el(doc, "span", "diag-count", group.count.toLocaleString("ru")));
    toggle.setAttribute("aria-label", `${title.main}${title.code ? ` (${title.code})` : ""}: ` +
      `${findings(group.count)}${group.errors ? `, ошибок ${group.errors}` : ""}`);
    head.append(toggle);
    if (group.count > 0) {
      const fix = button(doc, "Исправить", () => {
        this.fix(next.extra, group.count, `${title.main}${title.code ? ` · ${title.code}` : ""}`);
      }, "diag-group-fix");
      fix.setAttribute("aria-label", `Исправить ${findings(group.count)}: ${title.main}`);
      head.append(fix);
    }
    const bar = meter(doc, group.count, max, row.dataset.severity);
    const body = el(doc, "div", "diag-group-body");
    body.setAttribute("role", "group");
    row.append(head, bar, body);
    if (title.sample) row.append(el(doc, "p", "diag-sample", title.sample));
    const flip = async (): Promise<void> => {
      const opened = !this.isOpen(key);
      if (opened) {
        this.open.add(key);
        this.closed.delete(key);
      } else {
        this.open.delete(key);
        this.closed.add(key);
      }
      await show(opened);
    };
    const show = async (opened: boolean): Promise<void> => {
      toggle.setAttribute("aria-expanded", String(opened));
      body.hidden = !opened;
      if (!opened) return;
      body.replaceChildren(el(doc, "p", "diag-loading", "Загрузка…"));
      const fresh = el(doc, "div");
      try {
        await this.fill(fresh, next, request, depth + 1);
      } catch (error) {
        fresh.replaceChildren(el(doc, "p", "diag-empty", messageOf(error)));
      }
      body.replaceChildren(...Array.from(fresh.childNodes));
    };
    if (group.count === 0) {
      toggle.disabled = true;
      body.hidden = true;
    } else {
      await show(this.isOpen(key));
    }
    return row;
  }

  private isOpen(key: string): boolean {
    return this.open.has(key) || (this.small && !this.closed.has(key));
  }

  private child(group: FindingGroup, level: Level): Level {
    if (level.kind === "check") {
      const extra = { ...level.extra, extension: group.extension_id ?? "", check_id: group.check_id ?? "" };
      return { kind: this.store.groupBy === "rule" ? "rule" : "items", extra };
    }
    if (level.kind === "rule") return { kind: "items", extra: { ...level.extra, rule: group.rule ?? "" } };
    return { kind: "items", extra: { ...level.extra, path: group.path ?? "" } };
  }

  private title(group: FindingGroup, level: Level): { main: string; code: string; sample: string } {
    if (level.kind === "check") {
      const check = this.checks.find((item) => item.extension_id === group.extension_id
        && item.check_id === group.check_id);
      return { main: check?.title ?? `${group.extension_id}/${group.check_id}`, code: "", sample: "" };
    }
    if (level.kind === "rule") {
      const rule = group.rule ?? "";
      const known = ruleTitle(rule);
      return { main: known === rule ? clip(group.sample || rule, 90) : known, code: rule, sample: "" };
    }
    return { main: group.path ?? "", code: "", sample: "" };
  }

  /** «По анализатору» names every enabled check, with zero for those that found nothing. */
  private withEmptyChecks(items: FindingGroup[], extra: Partial<DiagnosticsFilters>): FindingGroup[] {
    const filters = this.store.query(extra);
    const seen = new Set(items.map((item) => item.key));
    const empty = this.checks.filter((check) => !seen.has(`${check.extension_id}/${check.check_id}`)
      && (!filters.extension || filters.extension === check.extension_id)
      && (!filters.check_id || filters.check_id === check.check_id))
      .map((check): FindingGroup => ({
        kind: "check", key: `${check.extension_id}/${check.check_id}`,
        extension_id: check.extension_id, check_id: check.check_id, count: 0, errors: 0,
        warnings: 0, notes: 0, files: 0,
      }));
    return [...items, ...empty];
  }

  private async items(host: HTMLElement, extra: Partial<DiagnosticsFilters>, request: number,
    cursor: string): Promise<void> {
    const page = await this.client.request("analysis.findings", {
      session_id: this.sessionId, ...this.params(extra), limit: ITEMS, cursor,
    } as unknown as Record<string, JsonValue>) as FindingsPage;
    if (request !== this.request) return;
    const list = el(this.doc, "ul", "diag-items");
    list.append(...page.items.map((item) => this.itemRow(item)));
    host.append(list);
    if (page.next_cursor) {
      const more = button(this.doc, `Показать ещё (осталось ${page.total - host.querySelectorAll("li").length})`, () => {
        more.remove();
        void this.items(host, extra, this.request, page.next_cursor ?? "");
      }, "diag-more");
      host.append(more);
    }
  }

  private itemRow(item: FindingItem): HTMLElement {
    const doc = this.doc;
    const row = el(doc, "li", "diag-item");
    row.dataset.severity = item.severity;
    row.dataset.mark = item.since_start ?? "";
    const open = button(doc, "", () => { this.store.select(item); }, "diag-item-open");
    open.dataset.key = `item:${item.extension_id}/${item.rule}/${item.path}:${item.line}:${item.column}`;
    open.setAttribute("role", "treeitem");
    const where = el(doc, "code", "diag-place", `${item.path}:${item.line}`);
    open.append(el(doc, "span", "diag-dot"), where, el(doc, "span", "diag-message", clip(item.message, 160)));
    open.setAttribute("aria-label", `${SEVERITY[item.severity] ?? item.severity} ${item.rule} в ` +
      `${item.path}, строка ${item.line}: ${item.message}`);
    const mark = MARKS[item.since_start ?? ""];
    if (mark && item.since_start !== "known") open.append(el(doc, "span", "diag-mark", mark));
    const selected = this.store.selected;
    if (selected && selected.path === item.path && selected.line === item.line
      && selected.rule === item.rule && selected.column === item.column) {
      open.setAttribute("aria-current", "true");
    }
    row.append(open);
    return row;
  }

  private params(extra: Partial<DiagnosticsFilters>): DiagnosticsFilters {
    return this.store.query(extra);
  }

  private emptyText(): string {
    return this.store.active().length ? "По этому фильтру замечаний нет." : "Замечаний нет.";
  }
}

function findingsLeft(page: GroupsPage, shown: number): string {
  return `групп ещё ${Math.max(0, page.groups - shown)}`;
}
