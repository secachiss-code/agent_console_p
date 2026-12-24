import type { GroupsPage } from "../../contracts/finding_group";
import type { CheckStatus } from "../../contracts/project_state";
import type { DiagnosticsStore } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { button, el, meter, worst } from "./dom";
import { findings, ruleTitle } from "./labels";
import { TreemapView } from "./treemap_view";

const SVG = "http://www.w3.org/2000/svg";
const TOP_RULES = 8;

/**
 * The visual mode: severity ring, leading rules, checks, and the map. Every
 * chart is drawn from the server's exact sums for the present filters, and a
 * part of a chart is a button that sets its filter and returns to the list.
 */
export class ProblemsVisual {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly charts: HTMLElement;
  private readonly treemap: TreemapView;
  private request = 0;
  private checks: readonly CheckStatus[] = [];
  private rulesShown = TOP_RULES;

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore,
  ) {
    this.doc = doc;
    this.element = el(doc, "div", "diag-visual");
    this.charts = el(doc, "div", "diag-charts");
    this.treemap = new TreemapView(doc, client, sessionId, store);
    this.element.append(this.treemap.element, this.charts);
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    try {
      const [rules, checks] = await Promise.all([this.groups("rule"), this.groups("check")]);
      if (request !== this.request) return;
      this.charts.replaceChildren(this.ring(rules), this.rules(rules), this.checkBars(checks));
    } catch (error) {
      if (request === this.request) this.charts.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
    }
    await this.treemap.reload();
  }

  private groups(by: string): Promise<GroupsPage> {
    return this.client.request("analysis.groups", {
      session_id: this.sessionId, ...this.store.query(), group_by: by, limit: 100,
    } as unknown as Record<string, JsonValue>) as Promise<GroupsPage>;
  }

  private panel(title: string, note: string): HTMLElement {
    const box = el(this.doc, "section", "diag-chart");
    box.append(el(this.doc, "h4", "", title), el(this.doc, "p", "diag-muted", note));
    return box;
  }

  /** A ring by severity: the total in the middle, every part named and counted beside it. */
  private ring(page: GroupsPage): HTMLElement {
    const doc = this.doc;
    const box = this.panel("По важности", findings(page.total));
    const { errors, warnings, notes } = page.totals;
    const parts = [["error", "Ошибки", errors ?? 0], ["warning", "Предупреждения", warnings ?? 0],
      ["info", "Заметки", notes ?? 0]] as const;
    const total = page.total;
    const svg = doc.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 120 120");
    svg.setAttribute("class", "diag-ring");
    svg.setAttribute("aria-hidden", "true");
    const radius = 46;
    const length = 2 * Math.PI * radius;
    let offset = 0;
    const base = doc.createElementNS(SVG, "circle");
    for (const [name, value] of [["cx", "60"], ["cy", "60"], ["r", String(radius)]] as const) base.setAttribute(name, value);
    base.setAttribute("class", "diag-ring-base");
    svg.append(base);
    for (const [severity, , count] of parts) {
      if (!count || !total) continue;
      const arc = doc.createElementNS(SVG, "circle");
      for (const [name, value] of [["cx", "60"], ["cy", "60"], ["r", String(radius)]] as const) arc.setAttribute(name, value);
      const size = (count / total) * length;
      arc.setAttribute("stroke-dasharray", `${size} ${length - size}`);
      arc.setAttribute("stroke-dashoffset", String(-offset));
      arc.setAttribute("class", "diag-ring-part");
      arc.dataset.severity = severity;
      svg.append(arc);
      offset += size;
    }
    const middle = doc.createElementNS(SVG, "text");
    middle.setAttribute("x", "60");
    middle.setAttribute("y", "66");
    middle.setAttribute("class", "diag-ring-total");
    middle.textContent = total.toLocaleString("ru");
    svg.append(middle);
    const legend = el(doc, "ul", "diag-legend");
    for (const [severity, label, count] of parts) {
      const item = el(doc, "li");
      item.dataset.severity = severity;
      const share = total > 0 ? ` · ${Math.round((count / total) * 100)}%` : "";
      const pick = button(doc, `${label} ${count.toLocaleString("ru")}${share}`, () => {
        this.store.setFilters({ severity }, true);
      }, "diag-legend-item");
      pick.disabled = count === 0;
      item.append(el(doc, "span", "diag-dot"), pick);
      legend.append(item);
    }
    const body = el(doc, "div", "diag-ring-row");
    body.append(svg, legend);
    box.append(total ? body : el(doc, "p", "diag-empty", "Замечаний нет."));
    return box;
  }

  private rules(page: GroupsPage): HTMLElement {
    const doc = this.doc;
    const box = this.panel("Ведущие правила", `всего правил: ${page.groups}`);
    const shown = page.items.slice(0, this.rulesShown);
    const max = Math.max(1, ...shown.map((item) => item.count));
    const list = el(doc, "ul", "diag-bars");
    for (const group of shown) {
      const row = el(doc, "li");
      const severity = worst(group.errors, group.warnings);
      const rule = group.rule ?? "";
      const title = ruleTitle(rule, group.sample);
      const pick = button(doc, "", () => {
        this.store.setFilters({ extension: group.extension_id ?? "", check_id: group.check_id ?? "",
          rule }, true);
      }, "diag-bar-button");
      pick.append(el(doc, "code", "diag-code", rule), el(doc, "span", "diag-bar-title", title),
        meter(doc, group.count, max, severity), el(doc, "span", "diag-count", group.count.toLocaleString("ru")));
      pick.setAttribute("aria-label", `${rule}, ${title}: ${findings(group.count)}. Показать в списке.`);
      row.append(pick);
      list.append(row);
    }
    box.append(shown.length ? list : el(doc, "p", "diag-empty", "Нет данных."));
    if (page.items.length > shown.length) {
      box.append(button(doc, `Ещё правила (${page.items.length - shown.length})`, () => {
        this.rulesShown += TOP_RULES;
        void this.reload();
      }, "diag-more"));
    }
    return box;
  }

  private checkBars(page: GroupsPage): HTMLElement {
    const doc = this.doc;
    const box = this.panel("По проверкам", "включённые проверки, также без замечаний");
    const counts = new Map(page.items.map((item) => [item.key, item]));
    const rows = this.checks.map((check) => {
      const key = `${check.extension_id}/${check.check_id}`;
      const group = counts.get(key);
      return { check, key, count: group?.count ?? 0, severity: group ? worst(group.errors, group.warnings) : "info" };
    }).sort((a, b) => b.count - a.count || a.key.localeCompare(b.key));
    const max = Math.max(1, ...rows.map((row) => row.count));
    const list = el(doc, "ul", "diag-bars");
    for (const row of rows) {
      const item = el(doc, "li");
      const pick = button(doc, "", () => {
        this.store.setFilters({ extension: row.check.extension_id, check_id: row.check.check_id }, true);
      }, "diag-bar-button");
      pick.disabled = row.count === 0;
      pick.append(el(doc, "span", "diag-bar-title", row.check.title), meter(doc, row.count, max, row.severity),
        el(doc, "span", "diag-count", row.count.toLocaleString("ru")));
      pick.setAttribute("aria-label", `${row.check.title}: ${findings(row.count)}`);
      item.append(pick);
      list.append(item);
    }
    box.append(rows.length ? list : el(doc, "p", "diag-empty", "Проверки не включены."));
    return box;
  }
}
