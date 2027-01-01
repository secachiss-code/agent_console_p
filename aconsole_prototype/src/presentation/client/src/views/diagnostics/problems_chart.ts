import type { FindingGroup, GroupsPage } from "../../contracts/finding_group";
import type { CheckStatus } from "../../contracts/project_state";
import { NO_FILTERS, type DiagnosticsStore, type GroupBy } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { segmented } from "../../ui/glass";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el, worst } from "./dom";
import { type FixList, GroupPick, groupFilter } from "./group_pick";
import { findings, ruleTitle } from "./labels";
import { markSegment } from "./problems_view";
import type { FixGroup } from "./problems_list";

const PREVIEW = 8;
const SVG = "http://www.w3.org/2000/svg";

/** A severity summary and ranked groups. Only the selected group loads a preview. */
export class ProblemsChart {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly title: HTMLElement;
  private readonly ring: HTMLElement;
  private readonly by: HTMLElement;
  private readonly bars: HTMLElement;
  private readonly more: HTMLButtonElement;
  private expanded = false;
  private readonly pick: GroupPick;
  private checks: readonly CheckStatus[] = [];
  private page: GroupsPage | null = null;
  private chosen = "";
  private request = 0;
  private readonly gate = gateKey("diag-chart");

  constructor(doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, fixGroup: FixGroup, fixList: FixList) {
    this.doc = doc;
    this.element = el(doc, "div", "diag-chart diag-overview");
    const card = el(doc, "section", "diag-chart-card");
    card.setAttribute("aria-label", "Диаграмма замечаний");
    this.title = el(doc, "h3", "", "Замечания");
    this.ring = el(doc, "div", "diag-ring-row");
    this.by = el(doc, "div", "diag-chart-by");
    this.by.append(segmented<GroupBy>(doc, "Группировка",
      [["rule", "Правила"], ["file", "Файлы"], ["check", "Анализаторы"]], store.groupBy,
      (by) => { this.chosen = ""; store.setGroupBy(by); }));
    this.bars = el(doc, "ol", "diag-chart-bars");
    this.title.setAttribute("role", "status");
    this.title.setAttribute("aria-atomic", "true");
    this.bars.setAttribute("aria-label", "Группы замечаний");
    this.more = button(doc, "", () => {
      this.expanded = !this.expanded;
      this.updateRows();
      if (this.bars.querySelector("li[hidden] [aria-pressed=true]")) this.choose("");
    }, "diag-more");
    this.more.hidden = true;
    const heading = el(doc, "div", "diag-chart-heading");
    heading.append(this.title, this.by);
    card.append(heading, this.bars, this.more);
    this.pick = new GroupPick(doc, client, sessionId, store, fixGroup, fixList, () => { this.choose(""); });
    this.element.append(this.ring, card, this.pick.element);
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    if (!this.page) this.title.textContent = "Загрузка замечаний…";
    markSegment(this.by, this.store.groupBy);
    let page: GroupsPage;
    try {
      page = await this.client.request("analysis.groups", {
        session_id: this.sessionId, ...this.store.query(), group_by: this.store.groupBy, limit: 100,
      } as unknown as Record<string, JsonValue>) as GroupsPage;
    } catch (error) {
      if (request !== this.request) return;
      this.page = null;
      this.ring.hidden = true;
      this.title.textContent = "Не удалось загрузить замечания";
      this.more.hidden = true;
      const failure = el(this.doc, "li", "diag-reason", messageOf(error));
      failure.append(button(this.doc, "Повторить", () => { void this.reload(); }, "diag-more"));
      this.bars.replaceChildren(failure);
      this.showPick();
      return;
    }
    if (request !== this.request) return;
    afterPress(this.doc, this.gate, () => {
      if (request !== this.request) return;
      this.page = page;
      if (!page.items.some((group) => group.key === this.chosen)) this.chosen = "";
      this.draw(page);
      this.showPick();
    });
  }

  private draw(page: GroupsPage): void {
    const doc = this.doc;
    const { errors = 0, warnings = 0, notes = 0 } = page.totals;
    this.title.textContent = page.total ? findings(page.total)
      : this.store.active().length || this.store.filters.role ? "По этим фильтрам замечаний нет" : "Замечаний нет";
    this.ring.replaceChildren();
    if ([errors, warnings, notes].filter(Boolean).length > 1) {
      this.ring.append(this.donut(errors, warnings, notes));
    }
    this.ring.append(this.legend(errors, warnings, notes));
    this.ring.hidden = !page.total && !this.store.filters.severity;
    const max = page.items.reduce((most, group) => Math.max(most, group.count), 0);
    const rows = page.items.map((group) => {
      const row = el(doc, "li", "diag-chart-row");
      const pick = button(doc, "", () => { this.store.setFilters(groupFilter(group, this.store.groupBy), true); }, "diag-chart-pick");
      pick.dataset.key = group.key;
      pick.dataset.level = worst(group.errors, group.warnings);
      const fill = el(doc, "span", "diag-chart-fill");
      fill.style.width = `${max ? (group.count / max) * 100 : 0}%`;
      const track = el(doc, "span", "diag-chart-track");
      track.append(fill);
      const name = this.name(group);
      const label = el(doc, "span", "diag-chart-name");
      const rule = group.rule ?? group.key;
      const title = this.store.groupBy === "rule" ? ruleTitle(rule, group.sample) : name;
      const cut = this.store.groupBy === "file" ? name.lastIndexOf("/") : -1;
      const main = cut < 0 ? title : name.slice(cut + 1);
      let detail = "";
      if (cut >= 0) detail = name.slice(0, cut);
      else if (this.store.groupBy === "rule") detail = title === rule ? group.extension_id ?? "" : name;
      label.append(el(doc, "span", "diag-chart-main", main));
      if (detail) label.append(el(doc, "span", "diag-chart-meta", detail));
      pick.title = title === name ? name : `${title} · ${name}`;
      pick.append(label, track,
        el(doc, "span", "diag-chart-count", group.count.toLocaleString("ru")));
      pick.setAttribute("aria-label", `${pick.title}: ${findings(group.count)}. Показать в списке.`);
      const preview = button(doc, "Предпросмотр", () => { this.choose(group.key); }, "diag-chart-preview");
      preview.dataset.key = group.key;
      preview.title = "Просмотреть группу и выбрать замечания для исправления";
      preview.setAttribute("aria-label", `Предпросмотр: ${pick.title}`);
      preview.setAttribute("aria-pressed", String(group.key === this.chosen));
      row.append(pick, preview);
      return row;
    });
    if (!page.total) {
      const empty = el(doc, "li", "diag-empty", "Проблем по этому фильтру нет");
      if (this.store.active().length || this.store.filters.role) {
        empty.append(button(doc, "Сбросить фильтр", () => { this.store.setFilters(NO_FILTERS); }, "diag-more"));
      }
      rows.push(empty);
    }
    if (page.groups > page.items.length) {
      const rest = el(doc, "li", "diag-all-groups");
      rest.append(button(doc, `Открыть все группы в списке (${page.groups})`, () => {
        this.store.setMode("list");
      }, "diag-more"));
      rows.push(rest);
    }

    this.bars.replaceChildren(...rows);
    this.updateRows();
  }

  private updateRows(): void {
    const rows = this.bars.querySelectorAll<HTMLElement>(".diag-chart-row");
    this.more.hidden = rows.length <= PREVIEW;
    if (this.more.hidden) this.expanded = false;
    this.more.setAttribute("aria-expanded", String(this.expanded));
    this.more.textContent = this.expanded ? "Свернуть" : `Все группы · ${rows.length}`;
    rows.forEach((row, index) => {
      row.hidden = !this.expanded && index >= PREVIEW;
    });
    const rest = this.bars.querySelector<HTMLElement>(".diag-all-groups");
    if (rest) rest.hidden = !this.more.hidden && !this.expanded;
  }

  private choose(key: string): void {
    const previous = this.chosen;
    this.chosen = key === previous ? "" : key;
    for (const pick of Array.from(this.bars.querySelectorAll<HTMLElement>(".diag-chart-preview"))) {
      pick.setAttribute("aria-pressed", String(pick.dataset.key === this.chosen));
    }
    this.showPick();
    if (!this.chosen) {
      const rows = Array.from(this.bars.querySelectorAll<HTMLElement>("li:not([hidden]) .diag-chart-preview"));
      (rows.find((row) => row.dataset.key === previous) ?? rows[0])?.focus();
    }
  }

  private showPick(): void {
    const group = this.page?.items.find((item) => item.key === this.chosen) ?? null;
    this.element.classList.toggle("has-pick", group !== null);
    void this.pick.show(group, this.store.groupBy, group ? this.name(group) : "");
  }

  private name(group: FindingGroup): string {
    const by = this.store.groupBy;
    if (by === "file") return group.path ?? group.key;
    const check = this.checks.find((item) => item.extension_id === group.extension_id
      && item.check_id === group.check_id);
    if (by === "check") return check?.title ?? `${group.extension_id ?? ""} / ${group.check_id ?? ""}`;
    return `${group.rule ?? group.key} · ${group.extension_id ?? ""}`;
  }

  private donut(errors: number, warnings: number, notes: number): SVGElement {
    const doc = this.doc;
    const svg = doc.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 42 42");
    svg.setAttribute("class", "diag-donut");
    svg.setAttribute("aria-hidden", "true");
    const total = errors + warnings + notes;
    const circle = (level: string, share: number, offset: number): SVGElement => {
      const node = doc.createElementNS(SVG, "circle");
      for (const [name, value] of [["cx", "21"], ["cy", "21"], ["r", "15.9"], ["fill", "none"],
        ["stroke-width", "5"], ["pathLength", "100"], ["stroke-dasharray", `${share} ${100 - share}`],
        ["stroke-dashoffset", String(25 - offset)]] as const) node.setAttribute(name, value);
      node.dataset.level = level;
      return node;
    };
    svg.append(circle("track", 100, 0));
    let offset = 0;
    for (const [level, value] of [["error", errors], ["warning", warnings], ["info", notes]] as const) {
      if (!total || !value) continue;
      const share = (value / total) * 100;
      svg.append(circle(level, share, offset));
      offset += share;
    }
    const text = doc.createElementNS(SVG, "text");
    for (const [name, value] of [["x", "21"], ["y", "23.5"], ["text-anchor", "middle"]] as const) text.setAttribute(name, value);
    text.textContent = total.toLocaleString("ru");
    if (text.textContent.length > 4) text.style.fontSize = `${Math.min(7, 39 / text.textContent.length)}px`;
    svg.append(text);
    return svg;
  }

  private legend(errors: number, warnings: number, notes: number): HTMLElement {
    const doc = this.doc;
    const list = el(doc, "div", "diag-ring-legend");
    for (const [level, value, label] of [["error", errors, "Ошибки"], ["warning", warnings, "Предупреждения"],
      ["info", notes, "Заметки"]] as const) {
      const on = this.store.filters.severity === level;
      const item = button(doc, "", () => {
        this.chosen = "";
        this.store.setFilters({ severity: on ? "" : level });
      }, "diag-ring-item");
      item.dataset.level = level;
      item.append(el(doc, "strong", "", value.toLocaleString("ru")), el(doc, "span", "", label));
      item.setAttribute("aria-pressed", String(on));
      item.setAttribute("aria-label", `${label}: ${value}. ${on ? "Снять фильтр" : "Показать только их"}.`);
      item.disabled = value === 0 && !on;
      list.append(item);
    }
    return list;
  }
}
