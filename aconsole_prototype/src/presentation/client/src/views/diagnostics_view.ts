import type { FixChoice } from "../contracts/finding_fix";
import type {
  CheckStatus, FindingItem, FindingsPage, ProjectStatus, RunItem, RunsPage,
} from "../contracts/project_state";
import {
  clock, describeCoverage, messageOf, ProjectStateFollower, type DiagnosticsFilter,
} from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";
import { FixControls } from "./fix_view";

/** Open Settings → Extensions, at one card; ``back`` runs when Settings close. */
export type OpenExtensions = (extension?: string, back?: () => void) => void;

const PAGE = 50;
const MAX_PAGE = 100;
const FILTERS: readonly (readonly [DiagnosticsFilter, string])[] = [
  ["all", "Все замечания"], ["session", "С начала сессии"],
  ["failed", "Сбои проверок"], ["runs", "Запуски и замеры"], ["fixes", "Исправления"],
];
const SEVERITY: Readonly<Record<string, string>> = {
  error: "⛔ Ошибка", warning: "⚠ Предупреждение", info: "ℹ Заметка",
};
const MARKS: Readonly<Record<string, string>> = {
  new: "Появилось во время сессии", worse: "Усилилось во время сессии",
  no_base: "Нет базы сравнения",
};
const RUN_STATES: Readonly<Record<string, string>> = {
  running: "выполняется", succeeded: "готово", failed: "сбой", timed_out: "превышено время",
  unavailable: "нельзя запустить", cancelled: "остановлено",
};

/** Index → Diagnostics: what the enabled checks say about the files as they are now. */
export class DiagnosticsView {
  private readonly doc: Document;
  private readonly summary: HTMLElement;
  private readonly checks: HTMLElement;
  private readonly message: HTMLElement;
  private readonly list: HTMLElement;
  private readonly more: HTMLButtonElement;
  private readonly filter: HTMLSelectElement;
  private readonly severity: HTMLSelectElement;
  private readonly path: HTMLInputElement;
  private readonly extension: HTMLSelectElement;
  private readonly rule: HTMLInputElement;
  private readonly scope: HTMLSelectElement;
  private readonly fixes: FixControls;
  private fixable = new Set<string>();
  private total = 0;
  private readonly reset: HTMLButtonElement;
  private readonly follower: ProjectStateFollower;
  private seq = "";
  private request = 0;
  private items: readonly (FindingItem | RunItem)[] = [];
  private cursor: string | null = null;
  private disposed = false;

  constructor(
    host: HTMLElement,
    private readonly client: WsClient,
    private readonly sessionId: string,
    private readonly summarized: (status: ProjectStatus) => void,
    private readonly openExtensions: OpenExtensions,
    profiles: readonly string[] = [],
  ) {
    this.doc = host.ownerDocument;
    const tools = this.el("form", "workspace-toolbar");
    this.filter = this.choice("Показать", FILTERS);
    this.severity = this.choice("Важность", [["", "Любая"], ["error", "Ошибки"],
      ["warning", "Предупреждения"], ["info", "Заметки"]]);
    this.extension = this.choice("Расширение", [["", "Все"]]);
    this.rule = this.el("input");
    this.rule.type = "search";
    this.rule.placeholder = "Правило";
    this.rule.setAttribute("aria-label", "Правило");
    this.path = this.el("input");
    this.path.type = "search";
    this.path.placeholder = "Файл или папка";
    this.path.setAttribute("aria-label", "Файл или папка");
    this.reset = this.button("Сбросить точку сравнения", () => { void this.resetBase(); });
    this.reset.title = "Считать новыми только проблемы, которые появятся с этого момента";
    for (const select of [this.filter, this.severity, this.extension]) {
      select.addEventListener("change", () => { void this.load(); });
      tools.append(select.parentElement ?? select);
    }
    for (const input of [this.path, this.rule]) {
      input.addEventListener("change", () => { void this.load(); });
    }
    tools.addEventListener("submit", (event) => { event.preventDefault(); void this.load(); });
    tools.append(this.rule, this.path, this.reset);
    this.summary = this.el("p", "index-progress");
    this.summary.setAttribute("role", "status");
    this.checks = this.el("ul", "diagnostics-checks");
    this.message = this.el("p", "workspace-status");
    this.list = this.el("ul", "diagnostics-list");
    this.more = this.button("Показать ещё", () => { void this.load(true); });
    this.more.hidden = true;
    this.fixes = new FixControls(this.doc, client, sessionId, profiles,
      (text) => { this.message.textContent = text; }, () => this.chosen());
    this.scope = this.choice("Объём", [["error", "Только ошибки"], ["filter", "Как в фильтре"]]);
    this.scope.title = "Что берёт «Исправить выбранные»";
    this.fixes.bar.prepend(this.scope.parentElement ?? this.scope);
    host.append(tools, this.fixes.bar, this.summary, this.checks, this.message,
      this.fixes.overview, this.list,
      this.more);
    this.follower = new ProjectStateFollower(client, sessionId, () => { this.follow(); });
  }

  dispose(): void {
    this.disposed = true;
    this.fixes.dispose();
    this.follower.dispose();
  }

  show(filter: DiagnosticsFilter): void {
    this.filter.value = filter;
    void this.load();
  }

  /** Read the list again only when the state it shows has really moved. */
  private follow(): void {
    const { status, online, error } = this.follower;
    if (status === null) {
      this.summary.textContent = error ?? (online ? "Загрузка…" : "Нет связи с AConsole");
      return;
    }
    this.summarized(status);
    const { coverage, freshness, totals, session } = status;
    const parts = [describeCoverage(status),
      `ошибок ${totals.errors}, предупреждений ${totals.warnings}, заметок ${totals.notes}`,
      `файлов ${coverage.files}`];
    if (coverage.syntax_errors) parts.push(`с ошибками синтаксиса ${coverage.syntax_errors}`);
    if (coverage.unread) parts.push(`не прочитано ${coverage.unread}`);
    parts.push(online ? `проверено ${clock(freshness.observed_at_ms)}`
      : `нет связи, состояние на ${clock(freshness.observed_at_ms)}`);
    if (session && session.started_revision !== null) {
      parts.push(`точка сравнения ${new Date(session.started_at_ms ?? 0).toLocaleString("ru")}`);
      if (session.without_base) parts.push(`без базы сравнения ${session.without_base}`);
    }
    this.summary.textContent = parts.join(" · ");
    this.reset.disabled = !online;
    this.renderChecks(status);
    this.renderExtensions(status);
    const seq = `${freshness.revision}:${freshness.state_seq}:${freshness.health}`;
    if (seq !== this.seq) {
      this.seq = seq;
      void this.load();
    }
  }

  /** The extensions of the enabled checks, for the filter; the chosen one stays. */
  private renderExtensions(status: ProjectStatus): void {
    this.fixable = new Set(status.checks.filter((check) => check.fixes)
      .map((check) => `${check.extension_id}/${check.check_id}`));
    const ids = [...new Set(status.checks.map((check) => check.extension_id))].sort();
    const known = Array.from(this.extension.options, (option) => option.value).slice(1);
    if (ids.join() === known.join()) return;
    const chosen = this.extension.value;
    this.extension.replaceChildren(this.text("option", "Все"), ...ids.map((id) => {
      const option = this.text("option", id);
      option.value = id;
      return option;
    }));
    (this.extension.options[0] as HTMLOptionElement).value = "";
    this.extension.value = ids.includes(chosen) ? chosen : "";
  }

  /** What «Исправить выбранные» takes: the filters of the list, errors only by default. */
  private async chosen(): Promise<{ choice: FixChoice; total: number } | null> {
    const filter = this.filter.value as DiagnosticsFilter;
    if (filter !== "all" && filter !== "session") return null;
    const choice: FixChoice = {
      path: this.path.value.trim(), rule: this.rule.value.trim(),
      severity: this.scope.value === "error" ? "error" : this.severity.value,
      extension: this.extension.value, since_start: filter === "session",
    };
    if (choice.severity === this.severity.value) return { choice, total: this.total };
    const page = await this.client.request("analysis.findings", {
      session_id: this.sessionId, limit: 1, ...choice,
    }) as FindingsPage;
    return { choice, total: page.total };
  }

  private renderChecks(status: ProjectStatus): void {
    this.keepFocus(this.checks, status.checks.length ? status.checks.map((check) =>
      this.checkRow(check)) : [this.emptyChecks()]);
  }

  private emptyChecks(): HTMLElement {
    const row = this.el("li");
    row.append(this.text("span", "Анализаторы для проекта не включены."),
      this.button("Открыть расширения", () => { this.openExtensions(); }));
    return row;
  }

  private checkRow(check: CheckStatus): HTMLElement {
    const row = this.el("li");
    const manual = check.trigger === "manual";
    row.dataset.state = check.failed ? "failed" : check.running || check.pending && !manual
      ? "pending" : "done";
    const facts = check.running ? ["выполняется"] : [];
    if (check.kind === "profile") facts.push("запускается вручную");
    else {
      facts.push(`проверено ${check.checked}`);
      if (check.pending) facts.push(`ожидает проверки ${check.pending}`);
      if (check.failed) facts.push(`сбой для ${check.failed}`);
      if (check.unread) facts.push(`не прочитано ${check.unread}`);
    }
    row.append(this.text("strong", check.title), this.text("span", facts.join(" · ")));
    if (check.reason) row.append(this.text("span", check.reason, "diagnostics-reason"));
    if (manual || check.failed) {
      row.append(this.runButton(check.extension_id, check.check_id,
        check.failed ? "Повторить" : "Запустить", check.running));
    }
    row.append(this.extensionButton(check.extension_id, check.check_id));
    return row;
  }

  /** The card of the extension in Settings; closing it returns here, or to the filter. */
  private extensionButton(extension: string, check: string): HTMLElement {
    const key = `extension:${extension}/${check}`;
    const button = this.button("Расширение", () => {
      this.openExtensions(extension, () => {
        const same = this.checks.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`);
        (same ?? this.filter).focus();
      });
    });
    button.dataset.key = key;
    button.setAttribute("aria-label", `Расширение ${extension} в настройках`);
    return button;
  }

  private runButton(extension: string, check: string, label: string, busy = false): HTMLElement {
    const button = this.button(label, () => {
      void this.command(() => this.client.request("analysis.run",
        { extension_id: extension, check_id: check }));
    });
    button.disabled = busy;
    button.dataset.key = `${extension}/${check}`;
    button.setAttribute("aria-label", `${label}: ${extension}/${check}`);
    return button;
  }

  private async resetBase(): Promise<void> {
    await this.command(() => this.client.request("analysis.resetBaseline",
      { session_id: this.sessionId }));
  }

  private async command(action: () => Promise<unknown>): Promise<void> {
    try {
      await action();
      await this.follower.refresh();
    } catch (error) {
      if (!this.disposed) this.message.textContent = messageOf(error);
    }
  }

  private async load(next = false): Promise<void> {
    if (this.client.state !== "open") return;
    const request = ++this.request;
    const filter = this.filter.value as DiagnosticsFilter;
    const runs = filter === "failed" || filter === "runs";
    const fixes = filter === "fixes";
    this.severity.disabled = this.path.disabled = this.rule.disabled = this.extension.disabled =
      runs || fixes;
    if (fixes) {
      this.more.hidden = true;
      this.message.textContent = "";
      this.fixes.showHistory(this.list);
      await this.fixes.refresh();
      return;
    }
    this.fixes.showHistory(null);
    const page = {
      session_id: this.sessionId, cursor: next ? this.cursor ?? "" : "",
      limit: next ? PAGE : Math.min(MAX_PAGE, Math.max(PAGE, this.items.length)),
    };
    try {
      const answer = (runs
        ? await this.client.request("analysis.runs", { ...page, failed: filter === "failed" })
        : await this.client.request("analysis.findings", {
          ...page, path: this.path.value.trim(), severity: this.severity.value,
          rule: this.rule.value.trim(), extension: this.extension.value,
          since_start: filter === "session",
        })) as RunsPage | FindingsPage;
      if (this.disposed || request !== this.request) return;
      this.items = next ? [...this.items, ...answer.items] : answer.items;
      this.cursor = answer.next_cursor ?? null;
      this.total = answer.total;
      this.more.hidden = this.cursor === null;
      const rows = this.items.map((item) => "run_id" in item ? this.runRow(item)
        : this.findingRow(item));
      this.keepFocus(this.list, rows);
      this.message.textContent = answer.total === 0 ? this.emptyText(filter)
        : `Показано ${this.items.length} из ${answer.total}`;
    } catch (error) {
      if (this.disposed || request !== this.request) return;
      // The list has changed under the cursor: start it again.
      if (next) void this.load();
      else this.message.textContent = messageOf(error);
    }
  }

  private emptyText(filter: DiagnosticsFilter): string {
    if (filter === "failed") return "Сбоев проверок нет.";
    if (filter === "runs") return "Запусков ещё не было.";
    const health = this.follower.status?.freshness.health;
    if (health === "clean") return "Проверено, замечаний нет.";
    if (health === "findings") {
      return filter === "session" ? "Во время сессии проблем не появилось."
        : "По этому фильтру замечаний нет.";
    }
    return health === "no_checks" ? "Нет включённых проверок."
      : health === "updating" ? "Проверка ещё не закончена." : "Часть файлов не проверена.";
  }

  private findingRow(item: FindingItem): HTMLElement {
    const row = this.el("li");
    row.dataset.severity = item.severity;
    row.dataset.mark = item.since_start ?? "";
    const head = this.el("div", "diagnostics-head");
    head.append(this.text("strong", SEVERITY[item.severity] ?? item.severity),
      this.text("code", `${item.path}:${item.line}`),
      this.text("span", `${item.extension_id} · ${item.rule}`));
    const mark = MARKS[item.since_start ?? ""];
    if (mark) head.append(this.text("span", mark, "diagnostics-mark"));
    const actions = this.el("div", "diagnostics-actions");
    actions.append(...this.fixes.actions(item,
      this.fixable.has(`${item.extension_id}/${item.check_id}`)));
    row.append(head, this.text("p", item.message), actions);
    return row;
  }

  private runRow(run: RunItem): HTMLElement {
    const row = this.el("li");
    row.dataset.state = run.state;
    const head = this.el("div", "diagnostics-head");
    head.append(this.text("strong", `${run.extension_id}/${run.check_id}`),
      this.text("span", `${RUN_STATES[run.state] ?? run.state} · ${clock(run.started_at_ms)} · ` +
        `файлов ${run.files} · ревизия ${run.revision}${run.current ? "" : " (устарела)"}`));
    row.append(head);
    if (run.reason) row.append(this.text("p", run.reason));
    if (["failed", "timed_out", "unavailable"].includes(run.state)) {
      row.append(this.runButton(run.extension_id, run.check_id, "Повторить"));
    }
    if (run.measurement) {
      const { scenario, duration_ms, functions, function_count } = run.measurement;
      const details = this.el("details");
      details.append(this.text("summary", `${scenario}: ${duration_ms.toFixed(1)} мс, ` +
        `функций ${function_count}`));
      const table = this.el("table", "settings-rules");
      const title = this.el("tr");
      for (const name of ["Функция", "Место", "Вызовы", "Всего, мс", "Сама, мс"]) {
        title.append(this.text("th", name));
      }
      table.append(title, ...functions.map((item) => {
        const line = this.el("tr");
        line.append(...[item.name, `${item.path}:${item.line}`, String(item.calls),
          item.total_ms.toFixed(1), item.own_ms.toFixed(1)].map((text) => this.text("td", text)));
        return line;
      }));
      details.append(table);
      row.append(details);
    }
    return row;
  }

  /** Replace the rows without taking the keyboard away from a pressed button. */
  private keepFocus(host: HTMLElement, rows: readonly HTMLElement[]): void {
    const active = this.doc.activeElement;
    const key = active instanceof HTMLElement && host.contains(active) ? active.dataset.key : null;
    const open = Array.from(host.children, (row) => row.querySelector("details")?.open === true);
    host.replaceChildren(...rows);
    rows.forEach((row, index) => {
      const details = row.querySelector("details");
      if (details && open[index]) details.open = true;
    });
    if (key) host.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
  }

  private choice(label: string, options: readonly (readonly [string, string])[]): HTMLSelectElement {
    const row = this.el("label");
    const select = this.el("select");
    for (const [value, title] of options) {
      const option = this.text("option", title);
      option.value = value;
      select.append(option);
    }
    row.append(this.doc.createTextNode(label), select);
    return select;
  }

  private button(label: string, act: () => void): HTMLButtonElement {
    const button = this.text("button", label);
    button.type = "button";
    button.addEventListener("click", act);
    return button;
  }

  private text<K extends keyof HTMLElementTagNameMap>(tag: K, text: string, className?: string): HTMLElementTagNameMap[K] {
    const node = this.el(tag, className);
    node.textContent = text;
    return node;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}
