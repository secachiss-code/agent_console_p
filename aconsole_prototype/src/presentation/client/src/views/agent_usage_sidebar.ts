import type { DialogSnapshot } from "./agent_dialog_view";
import type { WsClient } from "../transport/ws_client";
import type { RunningCliLimits } from "../contracts/cli_limits";
import { addDays, compact, today, type UsageReport, type UsageScope, type UsageEventsPage, type UsageSlice } from "./usage_report_model";

/** Live statistics shared by every terminal profile. The selected range is local to the view. */
export class AgentUsageSidebar {
  private readonly root: HTMLElement;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  private profile = "";
  private busy = false;
  private running = false;
  private scope: UsageScope = "all";
  private model = "";
  private end = addDays(today(this.tz), 1);
  private startSelection = "";
  private endSelection = "";
  private revision = 0;
  private report: UsageReport | null = null;
  private sessionReport: UsageReport | null = null;
  private latestModel = "";
  private dialog: DialogSnapshot = {};
  private dialogFingerprint = "";
  private limits: RunningCliLimits | undefined;
  private disposed = false;
  private unavailable = false;

  constructor(host: HTMLElement, private readonly client: WsClient, private readonly session: string, private readonly openUsage: (slice: UsageSlice) => void = () => {}) {
    this.root = host.ownerDocument.createElement("aside");
    this.root.className = "agent-usage-sidebar";
    this.root.setAttribute("aria-label", "Статистика агента");
    host.append(this.root);
    this.timer = setInterval(() => { void this.refresh(); }, 15000);
    this.render();
  }

  setAgent(profile: string, running: boolean, busy: boolean): void {
    const changed = this.profile !== profile;
    if (!changed && this.running === running && this.busy === busy) return;
    this.profile = profile;
    this.running = running;
    this.busy = busy;
    if (changed) {
      this.report = this.sessionReport = null;
      this.limits = undefined;
      this.latestModel = "";
      this.model = "";
      this.startSelection = this.endSelection = "";
      void this.refresh();
    }
    this.render();
  }

  setVisible(visible: boolean): void { this.root.hidden = !visible; }

  setDialog(dialog: DialogSnapshot): void {
    const kindChanged = this.dialog.agent_kind !== dialog.agent_kind;
    const fingerprint = JSON.stringify([dialog.agent_kind, dialog.model, dialog.context, dialog.entries?.filter((entry) => entry.kind === "tool").map((entry) => entry.name)]);
    if (fingerprint === this.dialogFingerprint) return;
    this.dialogFingerprint = fingerprint;
    this.dialog = dialog;
    if (kindChanged) void this.refresh();
    this.render();
  }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    this.root.remove();
  }

  private kind(): string | undefined {
    return this.dialog.agent_kind || ["codex", "claude", "opencode"].find((kind) => this.profile.toLowerCase().includes(kind));
  }

  private async refresh(): Promise<void> {
    if (this.disposed || this.client.state !== "open" || this.root.closest("[hidden]")) return;
    const revision = ++this.revision;
    const agent = this.kind();
    const filters = { agent: agent ? [agent] : [], model: this.model ? [this.model] : [] };
    try {
      const [report, sessionReport, limits, events] = await Promise.all([
        this.client.request("usage.read", { session_id: this.session, scope: this.scope, tz: this.tz,
          period: { from: addDays(this.end, -84), to: this.end }, bucket: "day", filters }),
        this.client.request("usage.read", { session_id: this.session, scope: "session", tz: this.tz,
          period: { from: addDays(today(this.tz), -3650), to: addDays(today(this.tz), 1) }, bucket: "year", filters: { agent: filters.agent } }),
        this.client.request("pty.runningLimits", {}),
        this.client.request("usage.events", { session_id: this.session, scope: "session", tz: this.tz,
          period: { from: addDays(today(this.tz), -3650), to: addDays(today(this.tz), 1) },
          filters: { agent: filters.agent }, limit: 1 }),
      ]);
      if (this.disposed || revision !== this.revision) return;
      this.report = report as UsageReport;
      this.sessionReport = sessionReport as UsageReport;
      this.limits = (limits as readonly RunningCliLimits[]).find((row) => row.session_id === this.session);
      this.latestModel = (events as UsageEventsPage).events[0]?.model ?? "";
      this.unavailable = false;
    } catch {
      if (this.disposed || revision !== this.revision) return;
      this.unavailable = true;
    }
    this.render();
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, text = ""): HTMLElementTagNameMap[K] {
    const element = this.root.ownerDocument.createElement(tag);
    element.textContent = text;
    return element;
  }

  private button(label: string, action: (event: MouseEvent) => void): HTMLButtonElement {
    const button = this.el("button", label);
    button.type = "button";
    button.addEventListener("click", action);
    return button;
  }

  private render(): void {
    const focused = this.root.ownerDocument.activeElement;
    const day = focused instanceof HTMLElement ? focused.dataset.day : undefined;
    const names: Record<string, string> = { codex: "Codex", claude: "Claude Code", opencode: "OpenCode" };
    const title = this.el("h3", names[this.kind() ?? ""] ?? (this.profile || "Агент"));
    const currentModel = this.el("p", this.dialog.model ? `Модель · ${this.dialog.model}` : this.latestModel ? `Последняя модель · ${this.latestModel}` : "Модель · —");
    const state = this.el("p", this.running ? (this.busy ? "● Выполняется" : "● Готов") : "○ Остановлен");
    const summary = this.sessionReport?.summary;
    const tokens = this.el("p", `Токены сессии · ${summary?.known ? compact(summary.full) : "—"}`);
    const breakdown = this.el("p", summary?.known ? `Ввод ${compact(summary.fresh)} · вывод ${compact(summary.output)} · кэш ${compact(summary.cache_read + summary.cache_write)}` : "");
    const cost = this.el("p", `Эквивалент API · ${summary?.cost_usd_est == null ? "—" : "≈ $" + summary.cost_usd_est.toFixed(3)}`);
    const models = this.el("section");
    models.append(this.el("h4", "Модели сессии"));
    for (const model of this.sessionReport?.breakdown.model ?? []) {
      const button = this.button(`${model.id} · ${compact(model.full)}`, () => {
        this.model = this.model === model.id ? "" : model.id;
        void this.refresh();
      });
      button.setAttribute("aria-pressed", String(this.model === model.id));
      const meter = this.el("progress");
      meter.max = Math.max(1, summary?.full ?? 1);
      meter.value = model.full;
      meter.setAttribute("aria-label", model.id);
      models.append(button, meter);
    }
    const quota = this.el("section");
    quota.append(this.el("h4", "Лимиты"));
    for (const window of this.limits?.windows ?? []) {
      const row = this.el("div");
      const meter = this.el("progress");
      meter.max = 100;
      meter.value = window.used_percent;
      meter.setAttribute("aria-label", window.label);
      row.append(this.el("span", `${window.label} · ${Math.round(window.used_percent)}%`), meter);
      if (window.resets_at !== null) row.append(this.el("p", `Сброс ${new Date(window.resets_at * 1000).toLocaleString("ru")}`));
      quota.append(row);
    }
    if (!this.limits?.windows.length) quota.append(this.el("p", "Нет данных"));
    const calendar = this.calendar();
    const tools = this.el("section");
    tools.append(this.el("h4", "Инструменты"));
    const counts = new Map<string, number>();
    for (const entry of this.dialog.entries ?? []) if (entry.kind === "tool") counts.set(entry.name, (counts.get(entry.name) ?? 0) + 1);
    for (const [name, count] of [...counts].sort((a, b) => b[1] - a[1])) {
      const meter = this.el("progress");
      meter.max = Math.max(1, ...counts.values());
      meter.value = count;
      meter.setAttribute("aria-label", name);
      tools.append(this.el("p", `${name} · ${count}`), meter);
    }
    const context = this.el("section");
    context.append(this.el("h4", "Контекст"));
    if (this.dialog.context != null) {
      const meter = this.el("progress");
      meter.max = 100; meter.value = this.dialog.context;
      meter.setAttribute("aria-label", "Заполнение контекста");
      context.append(this.el("p", `${Math.round(this.dialog.context)}%`), meter);
    } else context.append(this.el("p", "Нет данных"));
    this.root.replaceChildren(title, currentModel, state, context, tokens, breakdown, cost, quota, calendar, models, tools);
    if (this.unavailable) this.root.append(this.el("p", "Не удалось обновить статистику"));
    if (day) this.root.querySelector<HTMLButtonElement>(`[data-day="${CSS.escape(day)}"]`)?.focus();
  }

  private calendar(): HTMLElement {
    const section = this.el("section");
    const scope = this.el("select");
    scope.setAttribute("aria-label", "Область активности");
    for (const [value, label] of [["session", "Сессия"], ["project", "Проект"], ["all", "Все проекты"]] as const) {
      const option = this.el("option", label);
      option.value = value;
      scope.append(option);
    }
    scope.value = this.scope;
    scope.addEventListener("change", () => { this.scope = scope.value as UsageScope; void this.refresh(); });
    const nav = this.el("div");
    nav.className = "agent-calendar-nav";
    const move = (days: number) => {
      this.end = addDays(this.end, days);
      this.startSelection = this.endSelection = "";
      this.report = null;
      void this.refresh();
      this.render();
    };
    const next = this.button("›", () => move(84));
    next.disabled = this.end >= addDays(today(this.tz), 1);
    const previous = this.button("‹", () => move(-84));
    previous.setAttribute("aria-label", "Предыдущие 12 недель");
    next.setAttribute("aria-label", "Следующие 12 недель");
    nav.append(previous, this.el("span", `${addDays(this.end, -84).slice(5)} — ${addDays(this.end, -1).slice(5)}`), next);
    const grid = this.el("div");
    grid.className = "agent-calendar-grid";
    const rows = new Map(this.report?.series.map((row) => [row.key, row]) ?? []);
    const max = Math.max(1, ...Array.from(rows.values(), (row) => row.new));
    const first = addDays(this.end, -84);
    const offset = (new Date(first + "T00:00:00Z").getUTCDay() + 6) % 7;
    for (let i = 0; i < offset; i++) grid.append(this.el("span"));
    const low = [this.startSelection, this.endSelection].sort()[0] ?? "";
    const high = [this.startSelection, this.endSelection].sort()[1] ?? "";
    for (let i = 0; i < 84; i++) {
      const date = addDays(first, i);
      const row = rows.get(date);
      const selected = Boolean(low && date >= low && date <= high);
      const button = this.button("", (event) => {
        if (!event.shiftKey || !this.startSelection) this.startSelection = date;
        this.endSelection = date;
        this.render();
      });
      button.dataset.day = date;
      button.dataset.level = row?.new ? String(Math.max(1, Math.ceil(4 * Math.sqrt(row.new / max)))) : "0";
      button.setAttribute("aria-pressed", String(selected));
      button.title = `${date} · ${row?.known && this.report?.coverage.state !== "unknown" ? compact(row.new) + " новых токенов · " + row.requests + " запросов" : "нет данных"}${row?.cost_usd_est == null ? "" : " · $" + row.cost_usd_est.toFixed(3)}`;
      button.addEventListener("keydown", (event) => {
        const step = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 }[event.key];
        if (step === undefined) return;
        const nextDay = grid.querySelector<HTMLButtonElement>(`[data-day="${CSS.escape(addDays(date, step))}"]`);
        if (nextDay) { event.preventDefault(); nextDay.focus(); }
      });
      button.setAttribute("aria-label", button.title);
      grid.append(button);
    }
    section.append(this.el("h4", "Активность"), scope, nav, grid);
    if (low) {
      const selected = [...rows.values()].filter((row) => row.key >= low && row.key <= high);
      const sum = selected.reduce((total, row) => total + row.new, 0);
      const requests = selected.reduce((total, row) => total + row.requests, 0);
      const cost = selected.filter((row) => row.events > 0);
      const amount = cost.length && cost.every((row) => row.cost_usd_est != null)
        ? "$" + cost.reduce((total, row) => total + (row.cost_usd_est ?? 0), 0).toFixed(3) : "—";
      const detail = this.el("p", `${low}${high === low ? "" : ` — ${high}`} · ${selected.length && this.report?.coverage.state !== "unknown" ? compact(sum) + " новых токенов" : "нет данных"}`);
      section.append(detail, this.el("p", `Запросы · ${requests} · эквивалент ${amount}`),
        this.button("Открыть отчёт", () => {
          const agent = this.kind();
          this.openUsage({ scope: this.scope, period: { from: low, to: addDays(high, 1) },
            filters: { agent: agent ? [agent] : [], model: this.model ? [this.model] : [], session_ids: [], project_ids: [] } });
        }), this.button("Сбросить выбор", () => {
        this.startSelection = this.endSelection = "";
        this.render();
      }));
    }
    return section;
  }
}
