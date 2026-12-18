import type { CheckStatus, ProjectStatus, RunItem, RunsPage } from "../../contracts/project_state";
import type { DiagnosticsStore } from "../../store/diagnostics_store";
import { clock, messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { afterPress, gateKey } from "../../ui/press_gate";
import { segmented } from "../../ui/glass";
import type { OpenExtensions } from "../diagnostics_view";
import { button, el } from "./dom";
import { findings, plural } from "./labels";
import { markSegment } from "./problems_view";

const RUN_STATES: Readonly<Record<string, string>> = {
  running: "выполняется", succeeded: "готово", failed: "сбой", timed_out: "превышено время",
  unavailable: "нельзя запустить", cancelled: "остановлено",
};
const KINDS: Readonly<Record<string, string>> = {
  lint: "линтер", types: "типы", security: "безопасность", profile: "профилировщик",
  dead_code: "неиспользуемый код",
};

/**
 * «Анализаторы»: every enabled check with its scopes, progress and failures,
 * and the history of runs apart from the current findings.
 */
export class AnalyzersView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly checks: HTMLElement;
  private readonly runs: HTMLElement;
  private readonly runsNote: HTMLElement;
  private readonly runFilter: HTMLElement;
  private readonly more: HTMLButtonElement;
  private cursor: string | null = null;
  private items: RunItem[] = [];
  private request = 0;
  private counts = new Map<string, number>();
  private readonly gate = gateKey("analyzers");
  private drawnChecks = "";

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore, private readonly openExtensions: OpenExtensions,
    private readonly command: (action: () => Promise<unknown>) => Promise<void>,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-analyzers");
    this.element.setAttribute("aria-label", "Анализаторы");
    this.checks = el(doc, "ul", "diag-check-list");
    const history = el(doc, "section", "diag-runs");
    const head = el(doc, "div", "diag-runs-head");
    this.runFilter = segmented<"all" | "failed">(doc, "Запуски", [["all", "Все запуски"], ["failed", "Сбои"]],
      store.runsFailed ? "failed" : "all", (value) => { store.runsFailed = value === "failed"; void this.loadRuns(); });
    head.append(el(doc, "h4", "", "История запусков"), this.runFilter);
    this.runsNote = el(doc, "p", "diag-muted");
    this.runs = el(doc, "ul", "diag-run-list");
    this.more = button(doc, "Показать ещё", () => { void this.loadRuns(true); }, "diag-more");
    this.more.hidden = true;
    history.append(head, this.runsNote, this.runs, this.more);
    const extra = el(doc, "details", "diag-extra");
    extra.append(el(doc, "summary", "", "Дополнительно"),
      el(doc, "p", "diag-muted", "Точка сравнения — состояние, с которым сравниваются замечания " +
        "текущей сессии. Сброс сделает все нынешние замечания «известными»: новыми будут " +
        "считаться только те, что появятся после сброса."),
      button(doc, "Сбросить точку сравнения", () => {
        void this.command(() => this.client.request("analysis.resetBaseline", { session_id: this.sessionId }));
      }));
    this.element.append(this.checks, history, extra);
  }

  setCounts(counts: Map<string, number>): void {
    this.counts = counts;
  }

  render(status: ProjectStatus): void {
    const key = JSON.stringify([status.checks, [...this.counts]]);
    if (key === this.drawnChecks) return;
    afterPress(this.doc, `${this.gate}:checks`, () => {
      this.drawnChecks = key;
      this.drawChecks(status);
    });
  }

  private drawChecks(status: ProjectStatus): void {
    const rows = status.checks.length ? status.checks.map((check) => this.checkRow(check))
      : [this.emptyRow()];
    const focused = this.doc.activeElement instanceof HTMLElement && this.checks.contains(this.doc.activeElement)
      ? this.doc.activeElement.dataset.key : undefined;
    this.checks.replaceChildren(...rows);
    if (focused) this.checks.querySelector<HTMLElement>(`[data-key="${CSS.escape(focused)}"]`)?.focus();
  }

  async loadRuns(next = false): Promise<void> {
    markSegment(this.runFilter, this.store.runsFailed ? "failed" : "all");
    const request = ++this.request;
    try {
      const page = await this.client.request("analysis.runs", {
        session_id: this.sessionId, failed: this.store.runsFailed, limit: 50,
        cursor: next ? this.cursor ?? "" : "",
      }) as RunsPage;
      if (request !== this.request) return;
      afterPress(this.doc, `${this.gate}:runs`, () => { this.showRuns(page, next); });
    } catch (error) {
      if (request !== this.request) return;
      if (next) void this.loadRuns();
      else this.runsNote.textContent = messageOf(error);
    }
  }

  private showRuns(page: RunsPage, next: boolean): void {
    this.items = next ? [...this.items, ...page.items] : [...page.items];
    this.cursor = page.next_cursor ?? null;
    this.more.hidden = this.cursor === null;
    const open = new Set(Array.from(this.runs.querySelectorAll<HTMLElement>("details[open]"),
      (node) => node.dataset.run ?? ""));
    this.runs.replaceChildren(...this.items.map((run) => this.runRow(run, open.has(run.run_id))));
    this.runsNote.textContent = page.total === 0
      ? (this.store.runsFailed ? "Сбоев проверок нет." : "Запусков ещё не было.")
      : `Показано ${this.items.length} из ${page.total}`;
  }

  private emptyRow(): HTMLElement {
    const row = el(this.doc, "li", "diag-check");
    row.append(el(this.doc, "p", "", "Анализаторы для проекта не включены."),
      button(this.doc, "Открыть расширения", () => { this.openExtensions(); }));
    return row;
  }

  private checkRow(check: CheckStatus): HTMLElement {
    const doc = this.doc;
    const row = el(doc, "li", "diag-check");
    const manual = check.trigger === "manual";
    row.dataset.state = check.failed ? "failed" : check.running || (check.pending && !manual) ? "pending" : "done";
    const head = el(doc, "div", "diag-check-head");
    const key = `${check.extension_id}/${check.check_id}`;
    head.append(el(doc, "strong", "", check.title),
      el(doc, "span", "diag-muted", `${check.extension_id} · ${KINDS[check.kind] ?? check.kind} · ` +
        `${manual ? "запуск вручную" : "автоматически"}`),
      el(doc, "span", "diag-count", findings(this.counts.get(key) ?? 0)));
    row.append(head);
    const scopes = check.checked + check.pending + check.failed;
    if (check.kind === "profile" || (check.running && scopes === 0)) {
      if (check.running) {
        const busy = el(doc, "progress", "diag-progress");
        busy.setAttribute("aria-label", `${check.title}: выполняется`);
        row.append(busy);
      }
    } else if (scopes > 0) {
      const bar = el(doc, "progress", "diag-progress");
      bar.max = scopes;
      bar.value = check.checked;
      bar.setAttribute("aria-label", `${check.title}: проверено ${check.checked} из ${scopes} областей`);
      row.append(bar);
    }
    const facts: string[] = [];
    if (check.running) facts.push("выполняется");
    if (check.kind !== "profile") {
      facts.push(`актуальных областей ${check.checked}`);
      if (check.pending) facts.push(`ожидают ${check.pending}`);
      if (check.failed) facts.push(`со сбоем ${check.failed}`);
      if (check.unread) facts.push(`${plural(check.unread, "файл не прочитан", "файла не прочитаны", "файлов не прочитано")}`);
    }
    row.append(el(doc, "p", "diag-muted", facts.join(" · ") +
      (check.kind !== "profile" ? " (область — файл или весь проект)" : "")));
    if (check.reason) row.append(el(doc, "p", "diag-reason", check.reason));
    const actions = el(doc, "div", "diag-check-actions");
    if (manual || check.failed) {
      const label = check.failed ? "Повторить" : "Запустить";
      const run = button(doc, label, () => {
        void this.command(() => this.client.request("analysis.run",
          { extension_id: check.extension_id, check_id: check.check_id }));
      });
      run.disabled = check.running;
      run.dataset.key = `run:${key}`;
      run.setAttribute("aria-label", `${label}: ${check.title}`);
      actions.append(run);
    }
    if (check.failed) {
      actions.append(button(doc, "Журнал сбоя", () => {
        this.store.runsFailed = true;
        void this.loadRuns();
      }));
    }
    const settings = button(doc, "Расширение", () => {
      this.openExtensions(check.extension_id, () => {
        this.checks.querySelector<HTMLElement>(`[data-key="${CSS.escape(`ext:${key}`)}"]`)?.focus();
      });
    });
    settings.dataset.key = `ext:${key}`;
    settings.setAttribute("aria-label", `Расширение ${check.extension_id} в настройках`);
    actions.append(settings);
    if ((this.counts.get(key) ?? 0) > 0) {
      actions.append(button(doc, "Показать замечания", () => {
        this.store.setFilters({ extension: check.extension_id, check_id: check.check_id }, true);
      }));
    }
    row.append(actions);
    return row;
  }

  private runRow(run: RunItem, open: boolean): HTMLElement {
    const doc = this.doc;
    const row = el(doc, "li", "diag-run");
    row.dataset.state = run.state;
    const facts = `${RUN_STATES[run.state] ?? run.state} · ${clock(run.started_at_ms)} · ` +
      `${plural(run.files, "файл", "файла", "файлов")} · ревизия ${run.revision}` +
      (run.current ? "" : " · результат устарел");
    row.append(el(doc, "strong", "", `${run.extension_id}/${run.check_id}`), el(doc, "span", "diag-muted", facts));
    if (run.reason) row.append(el(doc, "pre", "diag-reason", run.reason));
    if (["failed", "timed_out", "unavailable"].includes(run.state)) {
      row.append(button(doc, "Повторить", () => {
        void this.command(() => this.client.request("analysis.run",
          { extension_id: run.extension_id, check_id: run.check_id }));
      }));
    }
    if (run.measurement) {
      const { scenario, duration_ms, functions, function_count } = run.measurement;
      const details = el(doc, "details");
      details.dataset.run = run.run_id;
      details.open = open;
      details.append(el(doc, "summary", "", `${scenario}: ${duration_ms.toFixed(1)} мс, функций ${function_count}`));
      const table = el(doc, "table", "settings-rules");
      const title = el(doc, "tr");
      for (const name of ["Функция", "Место", "Вызовы", "Всего, мс", "Сама, мс"]) title.append(el(doc, "th", "", name));
      table.append(title, ...functions.map((item) => {
        const line = el(doc, "tr");
        line.append(...[item.name, `${item.path}:${item.line}`, String(item.calls),
          item.total_ms.toFixed(1), item.own_ms.toFixed(1)].map((text) => el(doc, "td", "", text)));
        return line;
      }));
      details.append(table);
      row.append(details);
    }
    return row;
  }
}
