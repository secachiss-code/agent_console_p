import type { FixTarget } from "../../contracts/finding_fix";
import type { FindingGroup, Snippet } from "../../contracts/finding_group";
import type { FindingItem, FindingsPage } from "../../contracts/project_state";
import type { DiagnosticsFilters, DiagnosticsStore, GroupBy } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { button, el } from "./dom";
import { findings, plural } from "./labels";
import type { FixGroup } from "./problems_list";

const SHOWN = 50;

/** The filters that name exactly the findings of one group. */
export function groupFilter(group: FindingGroup, by: GroupBy): Partial<DiagnosticsFilters> {
  if (by === "file") return { path: group.path ?? group.key };
  if (by === "check") return { extension: group.extension_id ?? "", check_id: group.check_id ?? "" };
  return { extension: group.extension_id ?? "", check_id: group.check_id ?? "", rule: group.rule ?? "" };
}

/** Fix exactly these findings (some of a group were left out). */
export type FixList = (targets: readonly FixTarget[], title: string) => void;

/**
 * The right half of «Проблемы»: what the chosen bar holds. Its findings can be
 * left out one by one before «Исправить выбранные…»; the first one's code is shown.
 */
export class GroupPick {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private request = 0;
  private items: readonly FindingItem[] = [];
  private readonly left = new Set<string>();
  private group: FindingGroup | null = null;

  constructor(doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, private readonly fixGroup: FixGroup,
    private readonly fixList: FixList, private readonly back: () => void) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-pick");
    this.element.setAttribute("aria-label", "Выбранная группа");
    this.empty();
  }

  async show(group: FindingGroup | null, by: GroupBy, name: string): Promise<void> {
    const request = ++this.request;
    const same = group !== null && this.group?.key === group.key && this.group.count === group.count;
    this.group = group;
    if (group === null) {
      this.empty();
      return;
    }
    if (same) return;
    this.left.clear();
    const doc = this.doc;
    this.element.replaceChildren(el(doc, "p", "diag-loading", "Загрузка…"));
    let page: FindingsPage;
    try {
      page = await this.client.request("analysis.findings", {
        session_id: this.sessionId, ...this.store.query(groupFilter(group, by)), limit: SHOWN,
      } as unknown as Record<string, JsonValue>) as FindingsPage;
    } catch (error) {
      if (request === this.request) this.element.replaceChildren(el(doc, "p", "diag-empty", messageOf(error)));
      return;
    }
    if (request !== this.request) return;
    this.items = page.items;
    this.draw(group, by, name);
  }

  private empty(): void {
    const doc = this.doc;
    this.element.replaceChildren(el(doc, "h3", "", "Ничего не выбрано"),
      el(doc, "p", "diag-muted", "Выберите строку на диаграмме: здесь появятся её файлы, код и исправление."));
  }

  private draw(group: FindingGroup, by: GroupBy, name: string): void {
    const doc = this.doc;
    const head = el(doc, "header", "diag-pick-head");
    head.append(button(doc, "‹ К диаграмме", this.back, "diag-back diag-pick-back"),
      el(doc, "h3", "", `Выбрано ${group.count.toLocaleString("ru")} · ${name}`));
    const facts = [plural(group.files, "файл", "файла", "файлов")];
    if (group.errors) facts.push(`ошибок ${group.errors}`);
    if (group.warnings) facts.push(`предупреждений ${group.warnings}`);
    if (group.notes) facts.push(`заметок ${group.notes}`);
    const summary = el(doc, "p", "diag-muted", facts.join(" · "));
    const list = el(doc, "ul", "diag-pick-list");
    list.setAttribute("aria-label", "Замечания группы");
    const code = el(doc, "section", "diag-snippet");
    for (const item of this.items) {
      const key = `${item.path}:${item.line}:${item.column}:${item.rule}`;
      const row = el(doc, "li", "diag-pick-item");
      const keep = el(doc, "input");
      keep.type = "checkbox";
      keep.checked = !this.left.has(key);
      keep.setAttribute("aria-label", `Исправлять ${item.path}:${item.line}`);
      keep.addEventListener("change", () => {
        if (keep.checked) this.left.delete(key);
        else this.left.add(key);
        this.count(group, fix);
      });
      const open = button(doc, "", () => { void this.snippet(item, code); }, "diag-pick-open");
      open.append(el(doc, "code", "diag-place", `${item.path}:${item.line}`),
        el(doc, "span", "diag-pick-message", item.message));
      open.dataset.level = item.severity;
      row.append(keep, open);
      list.append(row);
    }
    const more = group.count > this.items.length
      ? el(doc, "p", "diag-muted", `Показаны первые ${this.items.length}; исключать можно среди них.`) : null;
    const actions = el(doc, "div", "diag-pick-actions");
    const fix = button(doc, "", () => { this.fix(group, by, name); }, "diag-primary");
    actions.append(button(doc, `Просмотреть все ${group.count.toLocaleString("ru")}`, () => {
      this.store.setFilters(groupFilter(group, by), true);
    }), fix);
    this.count(group, fix);
    this.element.replaceChildren(head, summary, list, ...(more ? [more] : []), actions, code);
    const first = this.items[0];
    if (first) void this.snippet(first, code);
  }

  private count(group: FindingGroup, fix: HTMLButtonElement): void {
    const chosen = group.count - this.left.size;
    fix.textContent = this.left.size ? `Исправить выбранные ${chosen}…` : "Исправить выбранные…";
    fix.disabled = chosen <= 0;
  }

  private fix(group: FindingGroup, by: GroupBy, name: string): void {
    if (!this.left.size) {
      this.fixGroup(groupFilter(group, by), group.count, name);
      return;
    }
    const targets = this.items.filter((item) => !this.left.has(`${item.path}:${item.line}:${item.column}:${item.rule}`))
      .map((item): FixTarget => ({ extension_id: item.extension_id, check_id: item.check_id, rule: item.rule,
        path: item.path, line: item.line, message: item.message, severity: item.severity }));
    this.fixList(targets, `${name}: ${findings(targets.length)}`);
  }

  private async snippet(item: FindingItem, host: HTMLElement): Promise<void> {
    const doc = this.doc;
    const request = this.request;
    host.replaceChildren(el(doc, "h4", "", `${item.path}:${item.line}`), el(doc, "p", "diag-message-short", item.message),
      el(doc, "p", "diag-loading", "Загрузка фрагмента…"));
    let answer: Snippet;
    try {
      answer = await this.client.request("analysis.snippet", { path: item.path, line: item.line }) as Snippet;
    } catch (error) {
      if (request === this.request) host.lastElementChild?.replaceWith(el(doc, "p", "diag-empty", messageOf(error)));
      return;
    }
    if (request !== this.request) return;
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
