/**
 * The Tokens panel: chooses the slice, asks ``usage.read`` and ``usage.events``, follows agents.
 *
 * The whole period feeds the charts; the slice (a selected interval under the
 * active filters) feeds the summary, breakdowns and table. A refresh replaces
 * figures and coverage together and keeps the slice, sorting, focus and open
 * sections. It pauses while the panel or the page is hidden.
 */

import type { WsClient } from "../transport/ws_client";
import {
  addDays, defaultPeriod, intervalPeriod, lostData, NO_FILTERS, periodName, today, toggleFilter,
  type GroupKind, type SortColumn, type UsageEventsPage, type UsageFilters, type UsageInterval,
  type UsagePeriod, type UsageReport, type UsageScope, type UsageSort, type UsageStep, type UsageSlice,
} from "./usage_report_model";
import { UsageReportView, type UsageEventsState } from "./usage_report_view";
import type { WorkspaceKey } from "./shell_view";
import { WebUsageView } from "./web_usage";

const POLL_MS = 15_000;
const SCOPES: readonly (readonly [UsageScope, string])[] = [
  ["session", "Эта сессия"], ["project", "Весь проект"], ["all", "Все проекты"],
];
const STEPS: readonly (readonly [UsageStep, string])[] = [
  ["day", "Дни"], ["month", "Месяцы"], ["year", "Годы"],
];

function messageOf(error: unknown): string {
  return error && typeof error === "object" && "message" in error
    ? String(error.message) : String(error);
}

const dates = (period: UsagePeriod) => ({ from: period.from, to: period.to });
const lists = (filters: UsageFilters) => ({
  agent: [...filters.agent], model: [...filters.model], session_ids: [...filters.session_ids],
  project_ids: [...filters.project_ids],
});

export class UsagePanel {
  private readonly tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  private scope: UsageScope = "project";
  private period: UsagePeriod;
  private step: UsageStep = "day";
  private filters: UsageFilters = NO_FILTERS;
  private selected: string | null = null;
  private sort: UsageSort = { column: "key", descending: true };
  private events: (UsageEventsState & { readonly period: UsagePeriod }) | null = null;
  private base: UsageReport | null = null;
  private slice: UsageReport | null = null;
  private unavailable = false;
  private shownQuery = "";
  private revision = 0;
  private poll: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private readonly status: HTMLElement;
  private readonly view: UsageReportView;
  private readonly web: WebUsageView;
  private readonly scopeSelect: HTMLSelectElement;
  private readonly from: HTMLInputElement;
  private readonly to: HTMLInputElement;
  private readonly stepButtons: HTMLButtonElement[] = [];
  private readonly onVisible = (): void => { if (!this.hidden()) void this.load(); };

  constructor(private readonly host: HTMLElement, private readonly client: WsClient,
    private readonly key: WorkspaceKey) {
    const doc = host.ownerDocument;
    this.period = defaultPeriod(today(this.tz));
    const toolbar = doc.createElement("form");
    toolbar.className = "workspace-toolbar usage-toolbar";
    const scope = this.scopeSelect = doc.createElement("select");
    for (const [id, title] of SCOPES) {
      const option = doc.createElement("option");
      option.value = id;
      option.textContent = title;
      scope.append(option);
    }
    scope.value = this.scope;
    scope.addEventListener("change", () => {
      this.scope = scope.value as UsageScope;
      this.filters = NO_FILTERS;
      this.selected = null;
      this.events = null;
      void this.load();
    });
    this.from = doc.createElement("input");
    this.to = doc.createElement("input");
    for (const input of [this.from, this.to]) {
      input.type = "date";
      input.required = true;
      input.addEventListener("change", () => { this.changePeriod(); });
    }
    const steps = doc.createElement("span");
    steps.className = "usage-steps";
    steps.setAttribute("role", "group");
    steps.setAttribute("aria-label", "Шаг графика");
    for (const [step, title] of STEPS) {
      const button = doc.createElement("button");
      button.type = "button";
      button.textContent = title;
      button.dataset.step = step;
      button.addEventListener("click", () => {
        this.step = step;
        this.selected = null;
        this.events = null;
        void this.load();
      });
      this.stepButtons.push(button);
      steps.append(button);
    }
    const reset = doc.createElement("button");
    reset.type = "button";
    reset.textContent = "Сбросить";
    reset.addEventListener("click", () => {
      this.period = defaultPeriod(today(this.tz));
      this.step = "day";
      this.filters = NO_FILTERS;
      this.selected = null;
      this.events = null;
      this.sort = { column: "key", descending: true };
      void this.load();
    });
    const refresh = doc.createElement("button");
    refresh.type = "submit";
    refresh.textContent = "Обновить";
    toolbar.addEventListener("submit", (event) => { event.preventDefault(); void this.load(); });
    toolbar.append(this.label("Охват", scope), this.label("С", this.from),
      this.label("По", this.to), steps, reset, refresh);
    this.status = doc.createElement("p");
    this.status.className = "workspace-status";
    this.status.setAttribute("role", "status");
    const content = doc.createElement("div");
    host.append(toolbar, this.status, content);
    this.web = new WebUsageView(host, client, content);
    this.view = new UsageReportView(content, {
      select: (key) => { this.selected = key; this.events = null; void this.load(); },
      filter: (kind, id) => { this.addFilter(kind, id); },
      sort: (column) => { this.reorder(column); },
      openEvents: (row) => { void this.openEvents(row); },
      moreEvents: () => { void this.moreEvents(); },
      closeEvents: () => { this.events = null; this.draw(); },
      economy: (on) => { void this.configure(on); },
      cacheSettings: () => {
        host.dispatchEvent(new CustomEvent("aconsole:settings", { detail: "cache", bubbles: true }));
      },
    });
    doc.addEventListener("visibilitychange", this.onVisible);
    void this.load();
  }

  openSlice(slice: UsageSlice): void {
    this.scope = slice.scope;
    this.scopeSelect.value = slice.scope;
    this.period = slice.period;
    this.filters = slice.filters;
    this.step = "day";
    this.selected = null;
    this.events = null;
    void this.load();
  }

  /** The panel came back on screen: show what agents did meanwhile. */
  shown(): void { void this.load(); }

  dispose(): void {
    this.disposed = true;
    this.revision += 1;
    if (this.poll !== null) clearTimeout(this.poll);
    this.host.ownerDocument.removeEventListener("visibilitychange", this.onVisible);
  }

  private label(title: string, control: HTMLElement): HTMLLabelElement {
    const label = this.host.ownerDocument.createElement("label");
    label.textContent = title;
    label.append(control);
    return label;
  }

  private changePeriod(): void {
    const from = this.from.value;
    const last = this.to.value;
    if (!from || !last || last < from) {
      this.status.textContent = "Конец периода должен быть не раньше начала.";
      return;
    }
    this.period = { from, to: addDays(last, 1) };
    this.selected = null;
    this.events = null;
    void this.load();
  }

  private addFilter(kind: GroupKind, id: string): void {
    this.filters = toggleFilter(this.filters, kind, id);
    this.events = null;
    void this.load();
  }

  private reorder(column: SortColumn): void {
    this.sort = this.sort.column === column ? { column, descending: !this.sort.descending }
      : { column, descending: column !== "key" };
    this.draw();
  }

  private hidden(): boolean {
    return this.host.ownerDocument.hidden || this.host.closest("[hidden]") !== null;
  }

  private request(period: UsagePeriod): Promise<UsageReport> {
    return this.client.request("usage.read", {
      session_id: this.key.sessionId, scope: this.scope, tz: this.tz, period: dates(period),
      bucket: this.step, filters: lists(this.filters),
    }) as Promise<UsageReport>;
  }

  /** Read the period and the slice together; neither is shown without the other. */
  private async load(): Promise<void> {
    if (this.disposed) return;
    const revision = ++this.revision;
    if (this.poll !== null) clearTimeout(this.poll);
    this.poll = null;
    this.from.value = this.period.from;
    this.to.value = addDays(this.period.to, -1);
    for (const button of this.stepButtons) {
      button.setAttribute("aria-pressed", String(button.dataset.step === this.step));
    }
    if (this.base === null) this.status.textContent = "Загрузка…";
    void this.web.load(this.scope, this.key.sessionId, this.period);
    try {
      const narrowed = this.selected === null ? null
        : intervalPeriod(this.selected, this.step, this.period);
      const [base, slice] = await Promise.all([this.request(this.period),
        narrowed === null ? null : this.request(narrowed)]);
      if (revision !== this.revision) return;
      // Only a repeat of the same question can lose what it answered before.
      const asked = JSON.stringify([this.scope, this.period, this.step, this.filters, this.selected]);
      this.unavailable = asked === this.shownQuery && lostData(this.base, base);
      this.shownQuery = asked;
      this.base = base;
      this.slice = slice ?? base;
      this.status.textContent = this.unavailable ? "" : this.describe(base);
      this.draw();
    } catch (error) {
      if (revision !== this.revision) return;
      this.status.textContent = `Не удалось обновить отчёт: ${messageOf(error)}`;
    }
    this.follow(revision);
  }

  private follow(revision: number): void {
    if (this.disposed || revision !== this.revision) return;
    this.poll = setTimeout(() => {
      if (this.hidden()) { this.follow(revision); return; }
      void this.load();
    }, POLL_MS);
  }

  private describe(report: UsageReport): string {
    const coverage = report.coverage;
    if (coverage.state === "unknown") {
      return "Расход неизвестен: ни один журнал агента ещё не прочитан для этого охвата.";
    }
    if (coverage.state === "partial") {
      const broken = coverage.sources.filter((source) =>
        ["rotated", "unavailable", "unlinked"].includes(source.state)).length;
      const reasons = [
        coverage.missing_projects.length ? `не прочитано проектов: ${coverage.missing_projects.length}` : "",
        broken ? `источников с пробелами: ${broken}` : "",
      ].filter(Boolean).join(", ");
      return `Учтена только часть расхода${reasons ? ` (${reasons})` : ""}. Подробности — в «Полноте данных».`;
    }
    return "";
  }

  private draw(): void {
    if (this.base === null || this.slice === null) return;
    this.view.render({ base: this.base, slice: this.slice, selected: this.selected,
      filters: this.filters, sort: this.sort, events: this.events, unavailable: this.unavailable });
  }

  private async configure(on: boolean): Promise<void> {
    try {
      await this.client.request("usage.configure", {
        session_id: this.key.sessionId, context_economy: on });
    } catch (error) {
      this.status.textContent = `Не удалось сохранить настройку: ${messageOf(error)}`;
    }
    await this.load();
  }

  private async openEvents(row: UsageInterval): Promise<void> {
    const period = intervalPeriod(row.key, this.step, this.period);
    this.events = { key: row.key, title: periodName(row.key), rows: [], next: "", loading: true,
      error: "", period };
    this.draw();
    await this.readEvents("");
  }

  private async moreEvents(): Promise<void> {
    if (this.events === null || !this.events.next) return;
    this.events = { ...this.events, loading: true };
    this.draw();
    await this.readEvents(this.events.next);
  }

  private async readEvents(cursor: string): Promise<void> {
    const opened = this.events;
    if (opened === null) return;
    try {
      const page = await this.client.request("usage.events", {
        session_id: this.key.sessionId, scope: this.scope, tz: this.tz,
        period: dates(opened.period), filters: lists(this.filters), limit: 50, cursor,
      }) as UsageEventsPage;
      if (this.events?.key !== opened.key) return;
      const lost = page.missing_projects.length
        ? `Не прочитано проектов: ${page.missing_projects.length}.` : "";
      this.events = { ...opened, rows: [...opened.rows, ...page.events], next: page.next_cursor,
        loading: false, error: lost };
    } catch (error) {
      if (this.events?.key !== opened.key) return;
      this.events = { ...opened, loading: false, error: `Не удалось прочитать события: ${messageOf(error)}` };
    }
    this.draw();
  }
}
