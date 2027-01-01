import type { FixQueue, FixTarget } from "../contracts/finding_fix";
import type { FixBatchView } from "../contracts/fix_batch";
import type { GroupsPage } from "../contracts/finding_group";
import type { FindingItem, ProjectStatus } from "../contracts/project_state";
import { DiagnosticsStore, type DiagnosticsFilters, type DiagnosticsSection } from "../store/diagnostics_store";
import {
  clock, describeCoverage, messageOf, ProjectStateFollower, type DiagnosticsFilter,
} from "../store/project_state_follower";
import type { JsonValue, WsClient } from "../transport/ws_client";
import { segmented } from "../ui/glass";
import { afterPress, gateKey } from "../ui/press_gate";
import { AnalyzersView } from "./diagnostics/analyzers_view";
import { button, el } from "./diagnostics/dom";
import { FixDialog } from "./diagnostics/fix_dialog";
import { FixesSection } from "./diagnostics/fixes_section";
import { findings, plural } from "./diagnostics/labels";
import { markSegment, ProblemsView } from "./diagnostics/problems_view";

/** Open Settings → Extensions, at one card; ``back`` runs when Settings close. */
export type OpenExtensions = (extension?: string, back?: () => void) => void;

const FIX_NOTICE = "fix.changed";
const FIX_THROTTLE_MS = 500;

/**
 * Index → Diagnostics: a short summary, then «Проблемы», «Анализаторы» and
 * «Исправления». The summary says how many findings there are, how fresh the
 * state is and what failed; every number in it opens its list.
 */
export class DiagnosticsView {
  readonly store = new DiagnosticsStore();
  private readonly doc: Document;
  private readonly summary: HTMLElement;
  private readonly message: HTMLElement;
  private readonly sections: HTMLElement;
  private readonly roles: HTMLElement;
  private readonly problems: ProblemsView;
  private readonly analyzers: AnalyzersView;
  private readonly fixes: FixesSection;
  private readonly dialog: FixDialog;
  private readonly follower: ProjectStateFollower;
  private readonly stops: (() => void)[] = [];
  private status: ProjectStatus | null = null;
  private seq = "";
  private fixTimer: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  private readonly gate = gateKey("diagnostics");
  private summaryFor = "";

  constructor(
    host: HTMLElement, private readonly client: WsClient, private readonly sessionId: string,
    private readonly summarized: (status: ProjectStatus) => void,
    private readonly openExtensions: OpenExtensions, _profiles: readonly string[] = [],
    private readonly batchesChanged: (batches: readonly FixBatchView[]) => void = () => {},
  ) {
    this.doc = host.ownerDocument;
    const doc = this.doc;
    this.summary = el(doc, "div", "diag-summary");
    this.summary.setAttribute("role", "group");
    this.summary.setAttribute("aria-label", "Сводка");
    this.roles = el(doc, "div", "diag-roles");
    this.roles.append(segmented<string>(doc, "Назначение файлов",
      [["source", "Исходники"], ["test", "Тесты"], ["ci", "CI/CD"], ["", "Все"]], this.store.filters.role,
      (role) => { this.store.setFilters({ role }); }));
    this.message = el(doc, "p", "workspace-status");
    this.message.setAttribute("role", "status");
    this.sections = el(doc, "div", "diag-sections");
    this.sections.append(segmented<DiagnosticsSection>(doc, "Раздел диагностики",
      [["problems", "Проблемы"], ["checks", "Анализаторы"], ["fixes", "Исправления"]],
      this.store.section, (section) => { this.store.setSection(section); }));
    const say = (text: string): void => { this.message.textContent = text; };
    this.dialog = new FixDialog(doc, host, client, sessionId, (queue) => { this.started(queue); });
    this.problems = new ProblemsView(doc, client, sessionId, this.store,
      (extra, count, title) => { void this.fixGroup(extra, count, title); },
      (item) => { void this.fixOne(item); }, openExtensions, say,
      (targets, title) => { void this.dialog.open({ title: `Исправить: ${title}`, subtitle: "Выбрано вручную", findings: targets }); });
    this.analyzers = new AnalyzersView(doc, client, sessionId, this.store, openExtensions,
      (action) => this.command(action));
    this.fixes = new FixesSection(doc, client, this.store, say, (batches) => { this.batchesChanged(batches); });
    const top = el(doc, "div", "diag-top");
    top.append(this.roles, this.summary);
    host.append(top, this.message, this.problems.element,
      this.analyzers.element, this.fixes.element);
    this.stops.push(this.store.subscribe((what) => { this.changed(what); }));
    this.stops.push(client.onNotice((method) => { if (method === FIX_NOTICE) this.fixNotice(); }));
    this.follower = new ProjectStateFollower(client, sessionId, () => { this.follow(); });
    this.showSection();
    void this.fixes.reload();
  }

  /** The capsule of «Проблемы / Анализаторы / Исправления», for the top row. */
  get switcher(): HTMLElement {
    return this.sections;
  }

  dispose(): void {
    this.disposed = true;
    if (this.fixTimer !== null) clearTimeout(this.fixTimer);
    for (const stop of this.stops) stop();
    this.follower.dispose();
  }

  /** Follow a link from a beacon, the terminal or the sidebar. */
  show(filter: DiagnosticsFilter): void {
    if (filter.startsWith("batch:")) {
      this.store.openBatch(filter.slice("batch:".length));
      return;
    }
    if (filter === "fixes") return this.store.openBatch(null);
    if (filter === "failed" || filter === "runs") {
      this.store.runsFailed = filter === "failed";
      this.store.setSection("checks");
      void this.analyzers.loadRuns();
      return;
    }
    this.store.setFilters({ since_start: filter === "session" });
  }

  private changed(what: string): void {
    if (what === "selected") {
      this.problems.showSelected();
      return;
    }
    this.showSection();
    if (this.store.section === "problems") void this.loadProblems();
    if (this.store.section === "fixes") void this.fixes.reload();
  }

  private showSection(): void {
    const section = this.store.section;
    markSegment(this.sections, section);
    markSegment(this.roles, this.store.filters.role);
    this.roles.hidden = section !== "problems";
    this.summary.classList.toggle("has-legend", section === "problems" && this.store.mode === "chart"
      && !this.store.filters.role && !this.store.active().length);
    this.problems.element.hidden = section !== "problems";
    this.analyzers.element.hidden = section !== "checks";
    this.fixes.element.hidden = section !== "fixes";
    this.problems.showSelected();
  }

  private follow(): void {
    const { status, online, error } = this.follower;
    if (status === null) {
      this.summary.replaceChildren(el(this.doc, "p", "diag-muted",
        error ?? (online ? "Загрузка…" : "Нет связи с AConsole")));
      return;
    }
    this.status = status;
    this.summarized(status);
    this.problems.setChecks(status.checks);
    this.analyzers.render(status);
    this.drawSummary(status, online);
    const seq = `${status.freshness.revision}:${status.freshness.state_seq}:${status.freshness.health}`;
    if (seq === this.seq) return;
    this.seq = seq;
    void this.loadProblems();
    void this.loadCounts();
    if (this.store.section === "checks") void this.analyzers.loadRuns();
  }

  private drawSummary(status: ProjectStatus, online: boolean): void {
    const key = JSON.stringify([status.totals, status.session, status.failed_checks, status.coverage,
      status.freshness.health, Math.floor((status.freshness.observed_at_ms ?? 0) / 60_000), online]);
    if (key === this.summaryFor) return;  // The counters stay the same nodes.
    afterPress(this.doc, `${this.gate}:summary`, () => {
      this.summaryFor = key;
      this.paintSummary(status, online);
    });
  }

  /**
   * One line: how fresh the check is, then what needs a look apart from the
   * findings — failed analyzers, files left unchecked, findings new in the session.
   * The counts by severity live in the ring of «Проблемы».
   */
  private paintSummary(status: ProjectStatus, online: boolean): void {
    const doc = this.doc;
    const appeared = status.session?.appeared ?? 0;
    const health = status.freshness.health;
    const fresh = !online ? `Нет связи · состояние на ${clock(status.freshness.observed_at_ms)}`
      : health === "updating" ? "Проверка идёт…" : health === "partial"
        ? `Проверены не все файлы · ${describeCoverage(status)}`
        : `Проверка завершена · ${clock(status.freshness.observed_at_ms)}`;
    const line = el(doc, "span", "diag-freshness", fresh);
    line.dataset.health = online ? health : "offline";
    line.title = `файлов ${status.coverage.files.toLocaleString("ru")}` +
      (status.coverage.unread ? ` · не прочитано ${status.coverage.unread}` : "") +
      (status.coverage.syntax_errors ? ` · с ошибками синтаксиса ${status.coverage.syntax_errors}` : "");
    const flags: HTMLElement[] = [];
    const flag = (text: string, level: string, act: () => void): void => {
      const node = button(doc, text, act, "diag-flag");
      node.dataset.level = level;
      flags.push(node);
    };
    const { errors = 0, warnings = 0 } = status.totals;
    const level = (value: string): void => {
      this.store.setFilters({ severity: this.store.filters.severity === value ? "" : value });
    };
    if (errors) flag(`⨯ ${plural(errors, "ошибка", "ошибки", "ошибок")}`, "error", () => { level("error"); });
    if (warnings) {
      flag(`⚠ ${plural(warnings, "предупреждение", "предупреждения", "предупреждений")}`, "warning", () => { level("warning"); });
    }
    for (const node of flags) node.classList.add("diag-severity-link");
    if (health === "no_checks") {
      line.textContent = describeCoverage(status);
      flag("Открыть расширения", "info", () => { this.openExtensions(); });
    }
    if (status.failed_checks) flag(`Сбой анализатора: ${status.failed_checks}`, "failure", () => { this.show("failed"); });
    if (status.coverage.syntax_errors) {
      flag(`С ошибками синтаксиса: ${status.coverage.syntax_errors}`, "warning", () => { this.show("runs"); });
    }
    if (appeared) {
      flag(`Новые в сессии: ${appeared}`, "new", () => { this.store.setFilters({ severity: "", since_start: true }); });
    }
    this.summary.replaceChildren(line, ...flags);
  }

  private problemRequest = 0;

  private async loadProblems(): Promise<void> {
    const request = ++this.problemRequest;
    if (this.disposed || this.store.section !== "problems") return;
    try {
      const page = await this.client.request("analysis.groups", {
        session_id: this.sessionId, ...this.store.query(), group_by: "rule", limit: 1,
      } as unknown as Record<string, JsonValue>) as GroupsPage;
      if (request !== this.problemRequest || this.disposed) return;
      this.problems.setTotal(page.total);
    } catch { /* The list says what went wrong. */ }
    if (request === this.problemRequest && !this.disposed && this.store.section === "problems") {
      await this.problems.reload();
    }
  }

  private async loadCounts(): Promise<void> {
    try {
      const page = await this.client.request("analysis.groups", {
        session_id: this.sessionId, group_by: "check", limit: 100,
      }) as GroupsPage;
      this.analyzers.setCounts(new Map(page.items.map((item) => [item.key, item.count])));
      if (this.status) this.analyzers.render(this.status);
    } catch { /* Counts are a hint only. */ }
  }

  private async fixGroup(extra: Partial<DiagnosticsFilters>, count: number, title: string): Promise<void> {
    const choice = this.store.choice(extra);
    await this.dialog.open({ title: `Исправить: ${title}`, subtitle: `По выбору: ${findings(count)}`, choice });
  }

  private async fixOne(item: FindingItem): Promise<void> {
    const target: FixTarget = { extension_id: item.extension_id, check_id: item.check_id, rule: item.rule,
      path: item.path, line: item.line, message: item.message, severity: item.severity };
    await this.dialog.open({ title: `Исправить ${item.rule}`, subtitle: `${item.path}:${item.line}`, findings: [target] });
  }

  private started(queue: FixQueue): void {
    const added = queue.added ?? 0;
    this.message.textContent = added ? `Поставлено в очередь: ${added}` +
      (queue.duplicates ? `, уже были в очереди: ${queue.duplicates}` : "") : "Все выбранные замечания уже в очереди.";
    if (queue.batch_id) {
      const store = this.store;
      store.origin = { batch: queue.batch_id, filters: store.filters, mode: store.mode, groupBy: store.groupBy };
    }
    this.store.openBatch(queue.batch_id ?? null);
  }

  private fixNotice(): void {
    if (this.fixTimer !== null) return;
    this.fixTimer = setTimeout(() => {
      this.fixTimer = null;
      if (!this.disposed) void this.fixes.reload();
    }, FIX_THROTTLE_MS);
  }

  private async command(action: () => Promise<unknown>): Promise<void> {
    try {
      await action();
      this.message.textContent = "";
      await this.follower.refresh();
    } catch (error) {
      this.message.textContent = messageOf(error);
    }
    await this.analyzers.loadRuns();
  }
}
