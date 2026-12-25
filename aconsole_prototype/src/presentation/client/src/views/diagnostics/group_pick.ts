import type { FixTarget } from "../../contracts/finding_fix";
import type { FindingGroup, Snippet } from "../../contracts/finding_group";
import type { FindingItem, FindingsPage } from "../../contracts/project_state";
import type { DiagnosticsFilters, DiagnosticsStore, GroupBy } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { button, el } from "./dom";
import { findings, plural } from "./labels";
import type { FixGroup } from "./problems_list";

const PAGE = 50;

/** The filters that name exactly the findings of one group. */
export function groupFilter(group: FindingGroup, by: GroupBy): Partial<DiagnosticsFilters> {
  if (by === "file") return { path: group.path ?? group.key };
  if (by === "check") return { extension: group.extension_id ?? "", check_id: group.check_id ?? "" };
  return { extension: group.extension_id ?? "", check_id: group.check_id ?? "", rule: group.rule ?? "" };
}

/** Fix exactly these findings: the rows a person ticked. */
export type FixList = (targets: readonly FixTarget[], title: string) => void;

function keyOf(item: FindingItem): string {
  return `${item.path}:${item.line}:${item.column}:${item.rule}:${item.extension_id}:${item.check_id}`;
}

/**
 * The right half of «Проблемы»: what the chosen bar holds, a page at a time.
 *
 * Two choices that never mix: the whole group (sent as filters, so the server
 * counts it) or, once a row is unticked, a manual set of exactly the ticked rows
 * (sent as findings). A later page adds rows unticked to a manual set. The
 * whole-group action comes back only through «Сбросить выбор».
 */
export class GroupPick {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private request = 0;
  private items: FindingItem[] = [];
  private cursor: string | null = null;
  /** ``null``: the whole group; a set: the ticked rows of a manual choice. */
  private manual: Set<string> | null = null;
  private group: FindingGroup | null = null;
  private by: GroupBy = "rule";
  private name = "";
  private readonly code: HTMLElement;
  private snippetRequest = 0;
  private current: FindingItem | null = null;

  constructor(doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, private readonly fixGroup: FixGroup,
    private readonly fixList: FixList, private readonly back: () => void) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-pick");
    this.element.setAttribute("aria-label", "Выбранная группа");
    this.code = el(doc, "section", "diag-snippet");
  }

  async show(group: FindingGroup | null, by: GroupBy, name: string): Promise<void> {
    const same = group !== null && this.group?.key === group.key && this.group.count === group.count
      && this.by === by;
    this.group = group;
    this.by = by;
    this.name = name;
    if (group === null) {
      ++this.request;
      this.element.replaceChildren();
      return;
    }
    if (same) return;
    this.current = null;
    this.code.replaceChildren();
    this.items = [];
    this.cursor = null;
    this.manual = null;
    this.element.replaceChildren(this.backButton(), el(this.doc, "p", "diag-loading", "Загрузка…"));
    await this.more(true);
  }

  private async more(first: boolean): Promise<void> {
    const group = this.group;
    if (group === null) return;
    const request = first ? ++this.request : this.request;
    let page: FindingsPage;
    try {
      page = await this.client.request("analysis.findings", {
        session_id: this.sessionId, ...this.store.query(groupFilter(group, this.by)), limit: PAGE,
        cursor: first ? "" : this.cursor ?? "",
      } as unknown as Record<string, JsonValue>) as FindingsPage;
    } catch (error) {
      if (request === this.request) {
        this.element.replaceChildren(this.backButton(), el(this.doc, "p", "diag-empty", messageOf(error)));
      }
      return;
    }
    if (request !== this.request) return;
    this.items.push(...page.items);
    this.cursor = page.next_cursor ?? null;
    this.draw();
    if (first && this.items[0]) void this.snippet(this.items[0]);
  }

  private backButton(): HTMLButtonElement {
    return button(this.doc, "‹ К диаграмме", this.back, "diag-back diag-pick-back");
  }

  private draw(): void {
    const group = this.group;
    if (group === null) return;
    const doc = this.doc;
    const head = el(doc, "header", "diag-pick-head");
    head.append(this.backButton(),
      el(doc, "h3", "", `${this.name} · ${findings(group.count)}`));
    const facts = [plural(group.files, "файл", "файла", "файлов")];
    if (group.errors) facts.push(`ошибок ${group.errors}`);
    if (group.warnings) facts.push(`предупреждений ${group.warnings}`);
    if (group.notes) facts.push(`заметок ${group.notes}`);
    const state = el(doc, "p", "diag-pick-state");
    const list = el(doc, "ul", "diag-pick-list");
    list.setAttribute("aria-label", "Замечания группы");
    const actions = el(doc, "div", "diag-pick-actions");
    for (const item of this.items) {
      const key = keyOf(item);
      const row = el(doc, "li", "diag-pick-item");
      const tick = el(doc, "input");
      tick.type = "checkbox";
      tick.checked = this.manual === null || this.manual.has(key);
      tick.setAttribute("aria-label", `Исправлять ${item.path}:${item.line}`);
      tick.addEventListener("change", () => { this.tick(key, tick.checked); });
      const open = button(doc, "", () => { void this.snippet(item); }, "diag-pick-open");
      const cut = item.path.lastIndexOf("/");
      const place = el(doc, "span", "diag-pick-place");
      const file = el(doc, "code", "diag-place");
      file.append(el(doc, "span", "", item.path.slice(cut + 1)), el(doc, "span", "", `:${item.line}`));
      place.append(file,
        el(doc, "span", "diag-pick-dir", cut > 0 ? item.path.slice(0, cut) : ""));
      open.title = `${item.path}:${item.line}`;
      open.setAttribute("aria-label", `${open.title} — ${item.message}`);
      open.append(place, el(doc, "span", "diag-pick-message", item.message));
      open.dataset.level = item.severity;
      open.setAttribute("aria-current", String(item === this.current));
      row.append(tick, open);
      list.append(row);
    }
    const rest = group.count - this.items.length;
    const loadMore = this.cursor && rest > 0
      ? button(doc, `Показать ещё ${Math.min(PAGE, rest)}`, () => { void this.more(false); }, "diag-small") : null;
    this.paintChoice(state, actions);
    this.element.replaceChildren(head, el(doc, "p", "diag-muted", facts.join(" · ")), state, list,
      ...(loadMore ? [loadMore] : []), actions, this.code);
  }

  private tick(key: string, on: boolean): void {
    if (this.manual === null) this.manual = new Set(this.items.map(keyOf));
    if (on) this.manual.add(key);
    else this.manual.delete(key);
    const state = this.element.querySelector<HTMLElement>(".diag-pick-state");
    const actions = this.element.querySelector<HTMLElement>(".diag-pick-actions");
    if (state && actions) this.paintChoice(state, actions);
  }

  /** «Показано 50 из 80 · Отмечено 49» and the actions with their exact counts. */
  private paintChoice(state: HTMLElement, actions: HTMLElement): void {
    const group = this.group;
    if (group === null) return;
    const doc = this.doc;
    const shown = `Показано ${this.items.length} из ${group.count}`;
    const all = button(doc, `Просмотреть все ${group.count} в списке`, () => {
      this.store.setFilters(groupFilter(group, this.by), true);
    });
    if (this.manual === null) {
      state.textContent = `${shown} · Исправляется вся группа`;
      const fix = button(doc, `Исправить всю группу · ${group.count}…`, () => {
        this.fixGroup(groupFilter(group, this.by), group.count, this.name);
      }, "diag-primary");
      actions.replaceChildren(all, fix);
      return;
    }
    const count = this.manual.size;
    state.textContent = `${shown} · Отмечено ${count}`;
    const fix = button(doc, `Исправить отмеченные · ${count}…`, () => {
      const ticked = this.manual ?? new Set<string>();
      const targets = this.items.filter((item) => ticked.has(keyOf(item))).map((item): FixTarget => ({
        extension_id: item.extension_id, check_id: item.check_id, rule: item.rule, path: item.path,
        line: item.line, message: item.message, severity: item.severity }));
      this.fixList(targets, `${this.name}: отмечено ${targets.length}`);
    }, "diag-primary");
    fix.disabled = count === 0;
    const reset = button(doc, "Сбросить выбор", () => {
      this.manual = null;
      this.draw();
    });
    actions.replaceChildren(all, reset, fix);
  }

  private async snippet(item: FindingItem): Promise<void> {
    const doc = this.doc;
    const host = this.code;
    const snippet = ++this.snippetRequest;
    this.current = item;
    this.element.querySelectorAll<HTMLElement>(".diag-pick-open").forEach((row, index) => {
      row.setAttribute("aria-current", String(this.items[index] === item));
    });

    const request = this.request;
    const title = el(doc, "h4");
    const cut = item.path.lastIndexOf("/");
    title.title = `${item.path}:${item.line}`;
    title.append(el(doc, "span", "diag-file-line", `${item.path.slice(cut + 1)}:${item.line}`));
    if (cut > 0) title.append(el(doc, "span", "diag-path", item.path.slice(0, cut)));
    host.replaceChildren(title, el(doc, "p", "diag-message-short", item.message),
      el(doc, "p", "diag-loading", "Загрузка фрагмента…"));
    let answer: Snippet;
    try {
      answer = await this.client.request("analysis.snippet", { path: item.path, line: item.line }) as Snippet;
    } catch (error) {
      if (request === this.request && snippet === this.snippetRequest) {
        host.lastElementChild?.replaceWith(el(doc, "p", "diag-empty", messageOf(error)));
      }
      return;
    }
    if (request !== this.request || snippet !== this.snippetRequest) return;
    const table = el(doc, "ol", "diag-code-lines");
    table.start = answer.first_line ?? 1;
    (answer.lines ?? []).forEach((line, index) => {
      const row = el(doc, "li", "", line || " ");
      if ((answer.first_line ?? 1) + index === answer.target) row.dataset.target = "true";
      table.append(row);
    });
    host.lastElementChild?.replaceWith(answer.lines?.length ? table
      : el(doc, "p", "diag-muted", answer.reason ?? "Фрагмент недоступен"));
  }
}
