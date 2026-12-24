import type { FindingGroup, GroupsPage } from "../../contracts/finding_group";
import type { CheckStatus } from "../../contracts/project_state";
import type { DiagnosticsStore, GroupBy } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { segmented } from "../../ui/glass";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el, worst } from "./dom";
import { type FixList, GroupPick, groupFilter } from "./group_pick";
import { findings } from "./labels";
import { markSegment } from "./problems_view";
import type { FixGroup } from "./problems_list";

const BARS = 14;
const SVG = "http://www.w3.org/2000/svg";

/**
 * «Проблемы» opens here: a ring of severities and the bars of the groups on the
 * left, the exact make-up of the chosen bar on the right. Choosing keeps the
 * chart; on a narrow panel the details take its place with a way back.
 */
export class ProblemsChart {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly title: HTMLElement;
  private readonly ring: HTMLElement;
  private readonly by: HTMLElement;
  private readonly bars: HTMLElement;
  private readonly pick: GroupPick;
  private checks: readonly CheckStatus[] = [];
  private page: GroupsPage | null = null;
  private chosen = "";
  private request = 0;
  private readonly gate = gateKey("diag-chart");

  constructor(doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, fixGroup: FixGroup, fixList: FixList) {
    this.doc = doc;
    this.element = el(doc, "div", "diag-chart");
    const card = el(doc, "section", "diag-chart-card");
    card.setAttribute("aria-label", "Диаграмма замечаний");
    this.title = el(doc, "h3", "", "Замечания");
    this.ring = el(doc, "div", "diag-ring-row");
    this.by = el(doc, "div", "diag-chart-by");
    this.by.append(segmented<GroupBy>(doc, "Группировка",
      [["rule", "Правила"], ["file", "Файлы"], ["check", "Анализаторы"]], store.groupBy,
      (by) => { this.chosen = ""; store.setGroupBy(by); }));
    this.bars = el(doc, "ol", "diag-chart-bars");
    this.bars.setAttribute("aria-label", "Группы замечаний");
    card.append(this.title, this.ring, this.by, this.bars);
    this.pick = new GroupPick(doc, client, sessionId, store, fixGroup, fixList, () => { this.choose(""); });
    this.element.append(card, this.pick.element);
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    markSegment(this.by, this.store.groupBy);
    let page: GroupsPage;
    try {
      page = await this.client.request("analysis.groups", {
        session_id: this.sessionId, ...this.store.query(), group_by: this.store.groupBy, limit: 100,
      } as unknown as Record<string, JsonValue>) as GroupsPage;
    } catch (error) {
      if (request === this.request) this.bars.replaceChildren(el(this.doc, "li", "diag-muted", messageOf(error)));
      return;
    }
    if (request !== this.request) return;
    afterPress(this.doc, this.gate, () => {
      this.page = page;
      if (!page.items.some((group) => group.key === this.chosen)) this.chosen = "";
      this.draw(page);
      this.showPick();
    });
  }

  private draw(page: GroupsPage): void {
    const doc = this.doc;
    const { errors = 0, warnings = 0, notes = 0 } = page.totals;
    this.title.textContent = page.total ? findings(page.total) : "Замечаний нет";
    this.ring.replaceChildren(this.donut(errors, warnings, notes), this.legend(errors, warnings, notes));
    const top = page.items.slice(0, BARS);
    const max = top.reduce((most, group) => Math.max(most, group.count), 0);
    const rows = top.map((group) => {
      const row = el(doc, "li", "diag-chart-row");
      const pick = button(doc, "", () => { this.choose(group.key); }, "diag-chart-pick");
      pick.dataset.key = group.key;
      pick.dataset.level = worst(group.errors, group.warnings);
      const fill = el(doc, "span", "diag-chart-fill");
      fill.style.width = `${max ? Math.max(3, Math.round((group.count / max) * 100)) : 0}%`;
      const track = el(doc, "span", "diag-chart-track");
      track.append(fill);
      pick.append(el(doc, "span", "diag-chart-name", this.name(group)), track,
        el(doc, "span", "diag-chart-count", group.count.toLocaleString("ru")));
      pick.setAttribute("aria-label", `${this.name(group)}: ${findings(group.count)}`);
      if (group.key === this.chosen) pick.setAttribute("aria-pressed", "true");
      row.append(pick);
      return row;
    });
    if (page.groups > top.length) {
      rows.push(el(doc, "li", "diag-muted", `Ещё групп: ${page.groups - top.length} — в «Списке».`));
    }
    if (!rows.length) rows.push(el(doc, "li", "diag-muted", "По этим фильтрам замечаний нет."));
    this.bars.replaceChildren(...rows);
  }

  private choose(key: string): void {
    this.chosen = key;
    for (const pick of Array.from(this.bars.querySelectorAll<HTMLElement>(".diag-chart-pick"))) {
      if (pick.dataset.key === key) pick.setAttribute("aria-pressed", "true");
      else pick.removeAttribute("aria-pressed");
    }
    this.showPick();
    if (!key) this.bars.querySelector<HTMLElement>(".diag-chart-pick")?.focus();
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
    svg.append(text);
    return svg;
  }

  private legend(errors: number, warnings: number, notes: number): HTMLElement {
    const doc = this.doc;
    const list = el(doc, "div", "diag-ring-legend");
    for (const [level, value, word] of [["error", errors, "ошибок"], ["warning", warnings, "предупреждений"],
      ["info", notes, "заметок"]] as const) {
      const on = this.store.filters.severity === level;
      const item = button(doc, "", () => {
        this.chosen = "";
        this.store.setFilters({ severity: on ? "" : level });
      }, "diag-ring-item");
      item.dataset.level = level;
      item.append(el(doc, "strong", "", value.toLocaleString("ru")), el(doc, "span", "", word));
      item.setAttribute("aria-pressed", String(on));
      item.setAttribute("aria-label", `${word}: ${value}. ${on ? "Снять фильтр" : "Показать только их"}.`);
      item.disabled = value === 0 && !on;
      list.append(item);
    }
    return list;
  }
}
