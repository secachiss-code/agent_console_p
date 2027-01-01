import type { CheckStatus, FindingItem } from "../../contracts/project_state";
import type { DiagnosticsFilters, DiagnosticsStore, GroupBy, ProblemsMode } from "../../store/diagnostics_store";
import type { WsClient } from "../../transport/ws_client";
import { segmented } from "../../ui/glass";
import type { OpenExtensions } from "../diagnostics_view";
import { button, el } from "./dom";
import { FindingInspector } from "./finding_inspector";
import { ProblemsList, type FixGroup } from "./problems_list";
import type { FixList } from "./group_pick";
import { ProblemsChart } from "./problems_chart";
import { ProblemsVisual } from "./problems_visual";

const SEARCH_MS = 250;

/**
 * «Проблемы»: the working list by default, the visual mode on request, one
 * set of filters for both, and the inspector beside the list (or instead of
 * it, in a narrow panel).
 */
export class ProblemsView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly list: ProblemsList;
  private readonly visual: ProblemsVisual;
  private readonly chart: ProblemsChart;
  private readonly inspector: FindingInspector;
  private readonly chips: HTMLElement;
  private readonly search: HTMLInputElement;
  private readonly severity: HTMLSelectElement;
  private readonly checkPick: HTMLSelectElement;
  private readonly path: HTMLInputElement;
  private readonly groupRow: HTMLElement;
  private readonly modeHost: HTMLElement;
  private readonly bulk: HTMLButtonElement;
  private readonly master: HTMLElement;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private checks: readonly CheckStatus[] = [];
  private total = 0;
  private readonly result: HTMLElement;
  private findingOrigin: HTMLElement | null = null;

  constructor(
    doc: Document, client: WsClient, sessionId: string, private readonly store: DiagnosticsStore,
    private readonly fixGroup: FixGroup, fixOne: (item: FindingItem) => void,
    openExtensions: OpenExtensions, say: (text: string) => void, fixList: FixList,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-problems");
    this.element.setAttribute("aria-label", "Проблемы");
    this.result = el(doc, "span", "diag-result-count");
    this.result.setAttribute("role", "status");
    this.result.setAttribute("aria-atomic", "true");
    const tools = el(doc, "div", "diag-tools");
    this.modeHost = el(doc, "div");
    this.modeHost.append(segmented<ProblemsMode>(doc, "Представление",
      [["chart", "Диаграмма"], ["list", "Список"], ["visual", "Карта"]], store.mode,
      (mode) => { store.setMode(mode); }));
    this.search = el(doc, "input", "diag-search");
    this.search.type = "search";
    this.search.placeholder = "Путь, правило или текст";
    this.search.setAttribute("aria-label", "Поиск замечаний");
    this.search.value = store.filters.search;
    this.search.addEventListener("input", () => { this.debounce(); });
    this.search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        this.applySearch();
      }
    });
    const more = el(doc, "details", "diag-filters");
    more.append(el(doc, "summary", "", "Фильтры"));
    this.severity = this.select("Важность", [["", "Любая"], ["error", "Ошибки"],
      ["warning", "Предупреждения"], ["info", "Заметки"]]);
    this.severity.addEventListener("change", () => { store.setFilters({ severity: this.severity.value }); });
    this.checkPick = this.select("Проверка", [["", "Все проверки"]]);
    this.checkPick.addEventListener("change", () => {
      const [extension = "", check = ""] = this.checkPick.value.split("/");
      store.setFilters({ extension, check_id: check });
    });
    this.path = el(doc, "input");
    this.path.type = "search";
    this.path.placeholder = "Файл или папка";
    this.path.setAttribute("aria-label", "Файл или папка");
    this.path.addEventListener("change", () => { store.setFilters({ path: this.path.value.trim() }); });
    const since = el(doc, "label", "diag-check");
    const sinceBox = el(doc, "input");
    sinceBox.type = "checkbox";
    sinceBox.addEventListener("change", () => { store.setFilters({ since_start: sinceBox.checked }); });
    since.append(sinceBox, doc.createTextNode(" Только новые в сессии"));
    more.append(this.severity.parentElement ?? this.severity, this.checkPick.parentElement ?? this.checkPick,
      this.path, since);
    this.bulk = button(doc, "Исправить…", () => {
      this.fixGroup({}, this.total, store.active().length || store.filters.role ? "Все замечания фильтра" : "Все замечания");
    }, "diag-bulk");
    tools.append(this.result, this.modeHost, this.search, more, this.bulk);
    this.chips = el(doc, "div", "diag-chips");
    this.chips.setAttribute("aria-live", "polite");
    this.chips.setAttribute("aria-label", "Активные фильтры");
    this.groupRow = el(doc, "div", "diag-groupby");
    this.groupRow.append(segmented<GroupBy>(doc, "Группировка",
      [["rule", "По типу"], ["file", "По файлам"], ["check", "По анализатору"]], store.groupBy,
      (by) => { store.setGroupBy(by); }));
    this.list = new ProblemsList(doc, client, sessionId, store, fixGroup, say);
    this.visual = new ProblemsVisual(doc, client, sessionId, store);
    this.chart = new ProblemsChart(doc, client, sessionId, store, fixGroup, fixList);
    this.inspector = new FindingInspector(doc, client, store, fixOne, openExtensions);
    this.inspector.element.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || this.doc.querySelector("dialog[open]")) return;
      event.preventDefault(); event.stopPropagation();
      this.store.select(null);
    });
    this.master = el(doc, "div", "diag-master");
    const body = el(doc, "div", "diag-body");
    this.master.append(this.groupRow, this.list.element, this.visual.element);
    body.append(this.master, this.inspector.element);
    this.element.append(tools, this.chips, this.chart.element, body);
    sinceBox.checked = store.filters.since_start;
    this.sync();
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
    this.list.setChecks(checks);
    this.visual.setChecks(checks);
    this.chart.setChecks(checks);
    this.inspector.setChecks(checks);
    const keys = checks.map((check) => `${check.extension_id}/${check.check_id}`);
    const known = Array.from(this.checkPick.options, (option) => option.value).slice(1);
    if (keys.join() !== known.join()) {
      this.checkPick.replaceChildren(this.option("", "Все проверки"),
        ...checks.map((check) => this.option(`${check.extension_id}/${check.check_id}`, check.title)));
    }
    this.syncInputs();
  }

  setTotal(total: number): void {
    this.total = total;
    this.result.textContent = `Найдено: ${total.toLocaleString("ru")}`;
    this.bulk.textContent = total ? `Исправить по фильтру · ${total.toLocaleString("ru")}…` : "Исправить по фильтру…";
    this.bulk.title = "Все замечания текущих фильтров, а не только выбранная группа";
    this.bulk.disabled = total === 0;
  }

  /** Read the present mode again with the present filters. */
  async reload(): Promise<void> {
    this.sync();
    if (this.store.mode === "list") await this.list.reload();
    else if (this.store.mode === "chart") await this.chart.reload();
    else await this.visual.reload();
  }

  showSelected(): void {
    const selected = this.store.selected;
    const active = this.doc.activeElement;
    if (selected !== null && active instanceof HTMLElement && this.list.element.contains(active)) {
      this.findingOrigin = active;
    }
    // Only a person inside the inspector is taken back to the list; the terminal and the search keep the focus.
    const inside = this.inspector.element.contains(active);
    this.inspector.show(selected);
    this.element.classList.toggle("has-detail", selected !== null && this.store.mode !== "chart");
    if (selected === null && inside) {
      const target = this.findingOrigin?.isConnected ? this.findingOrigin
        : this.list.element.querySelector<HTMLElement>(".diag-item-open, .diag-group-toggle");
      (target ?? this.search).focus({ preventScroll: true });
    }
    if (selected === null) this.findingOrigin = null;
  }

  private sync(): void {
    const mode = this.store.mode;
    const list = mode === "list";
    this.list.element.hidden = !list;
    this.groupRow.hidden = !list;
    this.visual.element.hidden = mode !== "visual";
    this.chart.element.hidden = mode !== "chart";
    (this.master.parentElement ?? this.master).hidden = mode === "chart";
    markSegment(this.modeHost, this.store.mode);
    markSegment(this.groupRow, this.store.groupBy);
    this.renderChips();
    this.syncInputs();
  }

  private syncInputs(): void {
    const { severity, extension, check_id, path, search } = this.store.filters;
    this.severity.value = severity;
    this.checkPick.value = extension && check_id ? `${extension}/${check_id}` : "";
    if (this.doc.activeElement !== this.path) this.path.value = path;
    if (this.doc.activeElement !== this.search) this.search.value = search;
    void this.checks;
  }

  private renderChips(): void {
    const active = this.store.active();
    this.chips.hidden = active.length === 0;
    this.chips.replaceChildren(...active.map(([key, label]) => {
      const chip = button(this.doc, `${label} ✕`, () => {
        const change: Partial<Record<keyof DiagnosticsFilters, string | boolean>> = { [key]: key === "since_start" ? false : "" };
        if (key === "extension") change.check_id = "";
        this.store.setFilters(change as Partial<DiagnosticsFilters>);
      }, "diag-chip");
      chip.setAttribute("aria-label", `Убрать фильтр: ${label}`);
      return chip;
    }), ...(active.length > 0 ? [button(this.doc, "Сбросить всё", () => {
      this.store.setFilters({ severity: "", extension: "", check_id: "", rule: "", path: "", search: "",
        since_start: false });
    }, "diag-chip-clear")] : []));
  }

  private debounce(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = setTimeout(() => { this.applySearch(); }, SEARCH_MS);
  }

  private applySearch(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    this.store.setFilters({ search: this.search.value.trim() });
  }

  private select(label: string, options: readonly (readonly [string, string])[]): HTMLSelectElement {
    const row = el(this.doc, "label", "diag-field");
    const select = el(this.doc, "select");
    select.append(...options.map(([value, title]) => this.option(value, title)));
    row.append(this.doc.createTextNode(label), select);
    return select;
  }

  private option(value: string, title: string): HTMLOptionElement {
    const option = el(this.doc, "option", "", title);
    option.value = value;
    return option;
  }
}

/** Show ``value`` as chosen in a segmented control that was changed from elsewhere. */
export function markSegment(host: HTMLElement, value: string): void {
  for (const item of Array.from(host.querySelectorAll<HTMLElement>(".segmented-item"))) {
    const on = item.dataset.value === value;
    item.setAttribute("aria-checked", String(on));
    item.tabIndex = on ? 0 : -1;
  }
}
