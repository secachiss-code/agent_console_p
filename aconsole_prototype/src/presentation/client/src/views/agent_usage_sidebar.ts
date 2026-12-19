import type { DialogSnapshot } from "./agent_dialog_view";
import type { WsClient } from "../transport/ws_client";
import type { RunningCliLimits } from "../contracts/cli_limits";
import { addDays, compact, today, type UsageReport, type UsageScope, type UsageEventsPage, type UsageSlice } from "./usage_report_model";

/** The blocks of the right column a person can show, hide, fold and reorder. */
export type UsageSection = "context" | "tokens" | "limits" | "activity" | "models" | "tools";
export const USAGE_SECTIONS: readonly UsageSection[] = ["context", "tokens", "limits", "activity", "models", "tools"];
const TITLES: Record<UsageSection, string> = {
  context: "Контекст", tokens: "Токены сессии", limits: "Лимиты", activity: "Активность",
  models: "Модели сессии", tools: "Инструменты",
};

export interface SidebarPrefs {
  readonly width: number;
  readonly collapsed: boolean;
  readonly order: readonly UsageSection[];
  readonly hidden: readonly UsageSection[];
  readonly closed: readonly UsageSection[];
}

export const SIDEBAR_WIDTH = { min: 180, max: 560, normal: 240, rail: 36 } as const;
export const SIDEBAR_PREFS_KEY = "aconsole.usageSidebar";

function sections(value: unknown): UsageSection[] {
  return Array.isArray(value)
    ? [...new Set(value.filter((item): item is UsageSection => USAGE_SECTIONS.includes(item as UsageSection)))] : [];
}

export function parseSidebarPrefs(raw: unknown): SidebarPrefs {
  const record = typeof raw === "object" && raw !== null ? raw as Record<string, unknown> : {};
  const order = sections(record["order"]);
  for (const section of USAGE_SECTIONS) if (!order.includes(section)) order.push(section);
  const width = typeof record["width"] === "number" && Number.isFinite(record["width"])
    ? Math.min(SIDEBAR_WIDTH.max, Math.max(SIDEBAR_WIDTH.min, Math.round(record["width"]))) : SIDEBAR_WIDTH.normal;
  return { width, collapsed: record["collapsed"] === true, order, hidden: sections(record["hidden"]), closed: sections(record["closed"]) };
}

// One view of the column for every terminal of this browser, like the other interface settings.
let prefs: SidebarPrefs | null = null;
const prefListeners = new Set<() => void>();

function storage(): Storage | null {
  try { return typeof localStorage === "undefined" ? null : localStorage; } catch { return null; }
}

export function sidebarPrefs(): SidebarPrefs {
  if (prefs === null) {
    let raw: unknown = null;
    try { raw = JSON.parse(storage()?.getItem(SIDEBAR_PREFS_KEY) ?? "null"); } catch { raw = null; }
    prefs = parseSidebarPrefs(raw);
  }
  return prefs;
}

export function setSidebarPrefs(change: Partial<SidebarPrefs>): void {
  prefs = parseSidebarPrefs({ ...sidebarPrefs(), ...change });
  try { storage()?.setItem(SIDEBAR_PREFS_KEY, JSON.stringify(prefs)); } catch { /* private mode */ }
  for (const listener of prefListeners) listener();
}

/** For tests: forget the cached value. */
export function resetSidebarPrefsForTests(): void { prefs = null; }

function resetIn(seconds: number): string {
  const minutes = Math.max(0, Math.round((seconds * 1000 - Date.now()) / 60000));
  if (minutes < 60) return `через ${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `через ${hours} ч ${minutes % 60} мин`;
  return `через ${Math.floor(hours / 24)} дн`;
}

interface Block { readonly box: HTMLDetailsElement; readonly content: HTMLElement; sig: string }

/** Live statistics shared by every terminal profile. The selected range is local to the view. */
export class AgentUsageSidebar {
  private readonly root: HTMLElement;
  private readonly handle: HTMLElement;
  private readonly title: HTMLElement;
  private readonly modelLine: HTMLElement;
  private readonly stateLine: HTMLElement;
  private readonly reload: HTMLButtonElement;
  private readonly customize: HTMLButtonElement;
  private readonly fold: HTMLButtonElement;
  private readonly settings: HTMLElement;
  private readonly body: HTMLElement;
  private readonly fault: HTMLElement;
  private readonly blocks = new Map<UsageSection, Block>();
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly onPrefs = (): void => { this.applyPrefs(); };
  private readonly stopDrag = (): void => { this.dragging = false; };
  private readonly tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  private profile = "";
  private busy = false;
  private running = false;
  private scope: UsageScope = "all";
  private model = "";
  private end = addDays(today(this.tz), 1);
  private startSelection = "";
  private endSelection = "";
  private dragging = false;
  private revision = 0;
  private reportRevision = 0;
  private report: UsageReport | null = null;
  private sessionReport: UsageReport | null = null;
  private latestModel = "";
  private dialog: DialogSnapshot = {};
  private dialogFingerprint = "";
  private limits: RunningCliLimits | undefined;
  private disposed = false;
  private unavailable = false;
  private loading = false;
  private updatedAt = 0;
  private calendarGrid: HTMLElement | null = null;
  private calendarDetail: HTMLElement | null = null;

  constructor(private readonly host: HTMLElement, private readonly client: WsClient, private readonly session: string, private readonly openUsage: (slice: UsageSlice) => void = () => {}) {
    const doc = host.ownerDocument;
    this.root = doc.createElement("aside");
    this.root.className = "agent-usage-sidebar";
    this.root.setAttribute("aria-label", "Статистика агента");
    this.handle = this.el("div");
    this.handle.className = "agent-usage-resize";
    this.handle.tabIndex = 0;
    this.handle.setAttribute("role", "separator");
    this.handle.setAttribute("aria-orientation", "vertical");
    this.handle.setAttribute("aria-label", "Ширина панели: перетащите или стрелки, двойной щелчок — по умолчанию");
    this.handle.title = "Перетащите, чтобы изменить ширину; двойной щелчок — по умолчанию";
    this.resizable();

    const head = this.el("header");
    head.className = "agent-usage-head";
    const tools = this.el("div");
    tools.className = "agent-usage-tools";
    this.reload = this.button("⟳", () => { void this.refresh(); });
    this.reload.title = "Обновить статистику";
    this.reload.setAttribute("aria-label", "Обновить статистику");
    this.customize = this.button("⚙", () => {
      this.settings.hidden = !this.settings.hidden;
      this.customize.setAttribute("aria-expanded", String(!this.settings.hidden));
      if (!this.settings.hidden) this.renderSettings();
    });
    this.customize.title = "Настроить панель";
    this.customize.setAttribute("aria-label", "Настроить панель");
    this.customize.setAttribute("aria-expanded", "false");
    this.fold = this.button("⇥", () => { setSidebarPrefs({ collapsed: !sidebarPrefs().collapsed }); });
    tools.append(this.reload, this.customize, this.fold);
    this.title = this.el("h3");
    this.modelLine = this.el("p");
    this.stateLine = this.el("p");
    this.stateLine.className = "agent-usage-state";
    head.append(tools, this.title, this.modelLine, this.stateLine);

    this.settings = this.el("div");
    this.settings.className = "agent-usage-settings";
    this.settings.hidden = true;
    this.body = this.el("div");
    this.body.className = "agent-usage-body";
    for (const section of USAGE_SECTIONS) {
      const box = this.el("details");
      box.dataset.section = section;
      const summary = this.el("summary", TITLES[section]);
      const content = this.el("div");
      box.append(summary, content);
      box.addEventListener("toggle", () => {
        const closed = sidebarPrefs().closed;
        const now = box.open ? closed.filter((item) => item !== section) : [...new Set([...closed, section])];
        if (now.length !== closed.length) setSidebarPrefs({ closed: now });
      });
      this.blocks.set(section, { box, content, sig: "\u0000" });
    }
    this.fault = this.el("p", "Не удалось обновить статистику");
    this.fault.className = "agent-usage-fault";
    this.fault.hidden = true;
    this.root.append(this.handle, head, this.settings, this.body, this.fault);
    host.append(this.root);
    prefListeners.add(this.onPrefs);
    doc.addEventListener("pointerup", this.stopDrag);
    this.timer = setInterval(() => { void this.refresh(); }, 15000);
    this.applyPrefs();
  }

  setAgent(profile: string, running: boolean, busy: boolean): void {
    const changed = this.profile !== profile;
    if (!changed && this.running === running && this.busy === busy) return;
    this.profile = profile;
    this.running = running;
    this.busy = busy;
    if (changed) {
      this.report = this.sessionReport = null;
      this.reportRevision++;
      this.limits = undefined;
      this.latestModel = "";
      this.model = "";
      this.startSelection = this.endSelection = "";
      void this.refresh();
    }
    this.render();
  }

  setVisible(visible: boolean): void {
    const shown = !this.root.hidden;
    this.root.hidden = !visible;
    // A column that was hidden skipped its polls: catch up as soon as it is seen again.
    if (visible && !shown) void this.refresh();
  }

  setDialog(dialog: DialogSnapshot): void {
    const kindChanged = this.dialog.agent_kind !== dialog.agent_kind;
    const fingerprint = JSON.stringify([dialog.agent_kind, dialog.model, dialog.context, this.toolCounts(dialog)]);
    if (fingerprint === this.dialogFingerprint) return;
    this.dialogFingerprint = fingerprint;
    this.dialog = dialog;
    if (kindChanged) void this.refresh();
    this.render();
  }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    prefListeners.delete(this.onPrefs);
    this.root.ownerDocument.removeEventListener("pointerup", this.stopDrag);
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
    this.setLoading(true);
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
      this.reportRevision++;
      this.limits = (limits as readonly RunningCliLimits[]).find((row) => row.session_id === this.session);
      this.latestModel = (events as UsageEventsPage).events[0]?.model ?? "";
      this.unavailable = false;
      this.updatedAt = Date.now();
    } catch {
      if (this.disposed || revision !== this.revision) return;
      this.unavailable = true;
    }
    this.setLoading(false);
    this.render();
  }

  private setLoading(loading: boolean): void {
    this.loading = loading;
    this.root.dataset.loading = String(loading);
    this.reload.disabled = loading;
    this.reload.title = loading ? "Обновляем…"
      : this.updatedAt ? `Обновить статистику · обновлено ${new Date(this.updatedAt).toLocaleTimeString("ru")}` : "Обновить статистику";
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

  private text(node: HTMLElement, value: string): void {
    if (node.textContent !== value) node.textContent = value;
  }

  /** Width, fold, order and visibility come from the shared settings. */
  private applyPrefs(): void {
    const view = sidebarPrefs();
    this.root.dataset.collapsed = String(view.collapsed);
    this.host.style.setProperty("--usage-width", `${view.collapsed ? SIDEBAR_WIDTH.rail : view.width}px`);
    this.handle.hidden = view.collapsed;
    this.handle.setAttribute("aria-valuenow", String(view.width));
    this.text(this.fold, view.collapsed ? "⇤" : "⇥");
    this.fold.title = view.collapsed ? "Развернуть панель" : "Свернуть панель";
    this.fold.setAttribute("aria-label", this.fold.title);
    let cursor = this.body.firstElementChild;
    for (const section of view.order) {
      const block = this.blocks.get(section);
      if (!block) continue;
      block.box.hidden = view.hidden.includes(section);
      const open = !view.closed.includes(section);
      if (block.box.open !== open) block.box.open = open;
      if (block.box !== cursor) this.body.insertBefore(block.box, cursor);
      else cursor = cursor.nextElementSibling;
    }
    if (!this.settings.hidden) this.renderSettings();
    this.render();
  }

  private renderSettings(): void {
    const view = sidebarPrefs();
    const focused = this.root.ownerDocument.activeElement;
    const focusKey = focused instanceof HTMLElement ? focused.dataset.setting : undefined;
    const rows = view.order.map((section, index) => {
      const row = this.el("div");
      row.className = "agent-usage-setting";
      const label = this.el("label");
      const check = this.el("input");
      check.type = "checkbox";
      check.checked = !view.hidden.includes(section);
      check.dataset.setting = `${section}:show`;
      check.addEventListener("change", () => {
        const hidden = sidebarPrefs().hidden.filter((item) => item !== section);
        setSidebarPrefs({ hidden: check.checked ? hidden : [...hidden, section] });
      });
      label.append(check, this.el("span", TITLES[section]));
      const move = (step: number, mark: string, name: string): HTMLButtonElement => {
        const button = this.button(mark, () => {
          const order = [...sidebarPrefs().order];
          const target = index + step;
          if (target < 0 || target >= order.length) return;
          [order[index], order[target]] = [order[target] as UsageSection, section];
          setSidebarPrefs({ order });
        });
        button.dataset.setting = `${section}:${mark}`;
        button.disabled = index + step < 0 || index + step >= view.order.length;
        button.setAttribute("aria-label", `${TITLES[section]}: ${name}`);
        return button;
      };
      row.append(label, move(-1, "↑", "выше"), move(1, "↓", "ниже"));
      return row;
    });
    const reset = this.button("Вид по умолчанию", () => {
      setSidebarPrefs({ order: USAGE_SECTIONS, hidden: [], closed: [], width: SIDEBAR_WIDTH.normal, collapsed: false });
    });
    this.settings.replaceChildren(this.el("h4", "Что показывать"), ...rows, reset);
    if (focusKey) {
      const again = this.settings.querySelector<HTMLElement>(`[data-setting="${CSS.escape(focusKey)}"]`);
      (again && !(again as HTMLButtonElement).disabled ? again : this.settings.querySelector<HTMLElement>(`[data-setting^="${CSS.escape(focusKey.split(":")[0] ?? "")}:"]`))?.focus();
    }
  }

  private resizable(): void {
    let startX = 0;
    let startWidth: number = SIDEBAR_WIDTH.normal;
    let width: number = SIDEBAR_WIDTH.normal;
    const clamp = (value: number): number => Math.min(SIDEBAR_WIDTH.max, Math.max(SIDEBAR_WIDTH.min, Math.round(value)));
    const move = (event: PointerEvent): void => {
      width = clamp(startWidth + startX - event.clientX);
      this.host.style.setProperty("--usage-width", `${width}px`);
    };
    const up = (event: PointerEvent): void => {
      this.handle.releasePointerCapture?.(event.pointerId);
      this.handle.removeEventListener("pointermove", move);
      this.handle.removeEventListener("pointerup", up);
      this.root.dataset.resizing = "false";
      setSidebarPrefs({ width });
    };
    this.handle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      startX = event.clientX;
      startWidth = width = sidebarPrefs().width;
      this.handle.setPointerCapture?.(event.pointerId);
      this.root.dataset.resizing = "true";
      this.handle.addEventListener("pointermove", move);
      this.handle.addEventListener("pointerup", up);
    });
    this.handle.addEventListener("dblclick", () => { setSidebarPrefs({ width: SIDEBAR_WIDTH.normal }); });
    this.handle.addEventListener("keydown", (event) => {
      const step = { ArrowLeft: 16, ArrowRight: -16 }[event.key];
      if (event.key === "Home") setSidebarPrefs({ width: SIDEBAR_WIDTH.normal });
      else if (step !== undefined) setSidebarPrefs({ width: clamp(sidebarPrefs().width + step) });
      else return;
      event.preventDefault();
    });
  }

  private toolCounts(dialog: DialogSnapshot): [string, number][] {
    const counts = new Map<string, number>();
    for (const entry of dialog.entries ?? []) if (entry.kind === "tool") counts.set(entry.name, (counts.get(entry.name) ?? 0) + 1);
    return [...counts].sort((a, b) => b[1] - a[1]);
  }

  /** Header lines always; a block only when its own data changed, so open lists and focus survive. */
  private render(): void {
    if (this.disposed) return;
    const names: Record<string, string> = { codex: "Codex", claude: "Claude Code", opencode: "OpenCode" };
    this.text(this.title, names[this.kind() ?? ""] ?? (this.profile || "Агент"));
    this.text(this.modelLine, this.dialog.model ? `Модель · ${this.dialog.model}` : this.latestModel ? `Последняя модель · ${this.latestModel}` : "Модель · —");
    this.text(this.stateLine, this.running ? (this.busy ? "● Выполняется" : "● Готов") : "○ Остановлен");
    this.stateLine.dataset.state = this.running ? (this.busy ? "busy" : "ready") : "off";
    this.root.title = sidebarPrefs().collapsed ? `${this.title.textContent} · ${this.stateLine.textContent}` : "";
    this.fault.hidden = !this.unavailable;
    const view = sidebarPrefs();
    if (view.collapsed) return;
    const summary = this.sessionReport?.summary;
    const minute = Math.floor(Date.now() / 60000);
    const sigs: Record<UsageSection, () => string> = {
      context: () => String(this.dialog.context),
      tokens: () => `${this.reportRevision}`,
      limits: () => JSON.stringify([this.limits?.windows, minute]),
      activity: () => JSON.stringify([this.reportRevision, this.scope, this.end, this.model, this.loading && !this.report]),
      models: () => JSON.stringify([this.reportRevision, this.model, summary?.full]),
      tools: () => this.dialogFingerprint,
    };
    const builders: Record<UsageSection, () => Node[]> = {
      context: () => this.contextBlock(),
      tokens: () => this.tokensBlock(),
      limits: () => this.limitsBlock(),
      activity: () => this.calendar(),
      models: () => this.modelsBlock(),
      tools: () => this.toolsBlock(),
    };
    for (const section of USAGE_SECTIONS) {
      const block = this.blocks.get(section);
      if (!block || block.box.hidden) continue;
      const sig = sigs[section]();
      if (sig === block.sig) continue;
      block.sig = sig;
      const focused = this.root.ownerDocument.activeElement;
      const day = focused instanceof HTMLElement && block.content.contains(focused) ? focused.dataset.day : undefined;
      block.content.replaceChildren(...builders[section]());
      if (day) block.content.querySelector<HTMLButtonElement>(`[data-day="${CSS.escape(day)}"]`)?.focus();
    }
  }

  private meter(value: number, max: number, label: string): HTMLProgressElement {
    const meter = this.el("progress");
    meter.max = Math.max(1, max);
    meter.value = value;
    meter.setAttribute("aria-label", label);
    return meter;
  }

  private contextBlock(): Node[] {
    if (this.dialog.context == null) return [this.el("p", "Нет данных")];
    const value = this.dialog.context;
    const meter = this.meter(value, 100, "Заполнение контекста");
    meter.dataset.level = value >= 85 ? "high" : value >= 60 ? "mid" : "low";
    return [this.el("p", `${Math.round(value)}% занято`), meter];
  }

  private tokensBlock(): Node[] {
    const summary = this.sessionReport?.summary;
    if (!summary?.known) return [this.el("p", this.sessionReport ? "Нет данных" : "Загрузка…")];
    const nodes: Node[] = [
      this.el("p", `Всего · ${compact(summary.full)}`),
      this.el("p", `Ввод ${compact(summary.fresh)} · вывод ${compact(summary.output)} · кэш ${compact(summary.cache_read + summary.cache_write)}`),
      this.el("p", `Эквивалент API · ${summary.cost_usd_est == null ? "—" : "≈ $" + summary.cost_usd_est.toFixed(3)}`),
    ];
    nodes.push(this.button("Отчёт по сессии", () => {
      const agent = this.kind();
      this.openUsage({ scope: "session", period: { from: addDays(today(this.tz), -3650), to: addDays(today(this.tz), 1) },
        filters: { agent: agent ? [agent] : [], model: [], session_ids: [], project_ids: [] } });
    }));
    return nodes;
  }

  private limitsBlock(): Node[] {
    const windows = this.limits?.windows ?? [];
    if (!windows.length) return [this.el("p", "Нет данных")];
    return windows.map((window) => {
      const row = this.el("div");
      row.className = "agent-usage-limit";
      const meter = this.meter(window.used_percent, 100, window.label);
      meter.dataset.level = window.used_percent >= 85 ? "high" : window.used_percent >= 60 ? "mid" : "low";
      row.append(this.el("span", `${window.label} · ${Math.round(window.used_percent)}%`), meter);
      if (window.resets_at !== null) {
        const reset = this.el("p", `Сброс ${resetIn(window.resets_at)}`);
        reset.title = new Date(window.resets_at * 1000).toLocaleString("ru");
        row.append(reset);
      }
      return row;
    });
  }

  private modelsBlock(): Node[] {
    const rows = this.sessionReport?.breakdown.model ?? [];
    if (!rows.length) return [this.el("p", "Нет данных")];
    const total = this.sessionReport?.summary.full ?? 1;
    const nodes: Node[] = [this.el("p", "Щелчок — показать в «Активности» только эту модель")];
    for (const model of rows) {
      const button = this.button(`${model.id} · ${compact(model.full)}`, () => {
        this.model = this.model === model.id ? "" : model.id;
        this.render();
        void this.refresh();
      });
      button.className = "agent-usage-model";
      button.setAttribute("aria-pressed", String(this.model === model.id));
      nodes.push(button, this.meter(model.full, total, model.id));
    }
    return nodes;
  }

  private toolsBlock(): Node[] {
    const counts = this.toolCounts(this.dialog);
    if (!counts.length) return [this.el("p", "Пока не вызывались")];
    const max = Math.max(...counts.map(([, count]) => count));
    return counts.flatMap(([name, count]) => [this.el("p", `${name} · ${count}`), this.meter(count, max, name)]);
  }

  private calendar(): Node[] {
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
    const move = (days: number): void => {
      this.end = addDays(this.end, days);
      this.startSelection = this.endSelection = "";
      this.report = null;
      this.render();
      void this.refresh();
    };
    const next = this.button("›", () => { move(84); });
    next.disabled = this.end >= addDays(today(this.tz), 1);
    const previous = this.button("‹", () => { move(-84); });
    previous.setAttribute("aria-label", "Предыдущие 12 недель");
    next.setAttribute("aria-label", "Следующие 12 недель");
    nav.append(previous, this.el("span", `${addDays(this.end, -84).slice(5)} — ${addDays(this.end, -1).slice(5)}`), next);
    const nodes: Node[] = [scope, nav];
    if (this.model) {
      const filter = this.button(`Модель: ${this.model} ✕`, () => { this.model = ""; this.render(); void this.refresh(); });
      filter.className = "agent-usage-filter";
      filter.title = "Снять фильтр по модели";
      nodes.push(filter);
    }
    const grid = this.el("div");
    grid.className = "agent-calendar-grid";
    grid.title = "Щелчок — день, перетаскивание или Shift+щелчок — период";
    const rows = new Map(this.report?.series.map((row) => [row.key, row]) ?? []);
    const max = Math.max(1, ...Array.from(rows.values(), (row) => row.new));
    const first = addDays(this.end, -84);
    const offset = (new Date(first + "T00:00:00Z").getUTCDay() + 6) % 7;
    for (let i = 0; i < offset; i++) grid.append(this.el("span"));
    const pick = (date: string, extend: boolean): void => {
      if (!extend || !this.startSelection) this.startSelection = date;
      this.endSelection = date;
      this.paintSelection();
    };
    for (let i = 0; i < 84; i++) {
      const date = addDays(first, i);
      const row = rows.get(date);
      // Keyboard activation; the mouse selects on press so a drag can extend the period.
      const button = this.button("", (event) => { if (event.detail === 0) pick(date, event.shiftKey); });
      button.dataset.day = date;
      button.dataset.level = row?.new ? String(Math.max(1, Math.ceil(4 * Math.sqrt(row.new / max)))) : "0";
      button.title = `${date} · ${row?.known && this.report?.coverage.state !== "unknown" ? compact(row.new) + " новых токенов · " + row.requests + " запросов" : "нет данных"}${row?.cost_usd_est == null ? "" : " · $" + row.cost_usd_est.toFixed(3)}`;
      button.setAttribute("aria-label", button.title);
      button.addEventListener("pointerdown", (event) => {
        if (event.button !== 0) return;
        this.dragging = true;
        pick(date, event.shiftKey);
      });
      button.addEventListener("pointerenter", () => { if (this.dragging) pick(date, true); });
      button.addEventListener("keydown", (event) => {
        const step = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -7, ArrowRight: 7 }[event.key];
        if (step === undefined) return;
        const nextDay = grid.querySelector<HTMLButtonElement>(`[data-day="${CSS.escape(addDays(date, step))}"]`);
        if (nextDay) { event.preventDefault(); nextDay.focus(); }
      });
      grid.append(button);
    }
    this.calendarGrid = grid;
    this.calendarDetail = this.el("div");
    this.calendarDetail.className = "agent-calendar-detail";
    nodes.push(grid, this.calendarDetail);
    if (!this.report && this.loading) nodes.push(this.el("p", "Загрузка…"));
    this.paintSelection();
    return nodes;
  }

  /** Selection changes repaint the days in place and rewrite the summary under the grid. */
  private paintSelection(): void {
    const grid = this.calendarGrid;
    const detail = this.calendarDetail;
    if (!grid || !detail) return;
    const [low = "", high = ""] = [this.startSelection, this.endSelection].sort();
    for (const button of Array.from(grid.querySelectorAll<HTMLButtonElement>("[data-day]"))) {
      const date = button.dataset.day ?? "";
      button.setAttribute("aria-pressed", String(Boolean(low && date >= low && date <= high)));
    }
    if (!low) {
      detail.replaceChildren();
      return;
    }
    const rows = (this.report?.series ?? []).filter((row) => row.key >= low && row.key <= high);
    const sum = rows.reduce((total, row) => total + row.new, 0);
    const requests = rows.reduce((total, row) => total + row.requests, 0);
    const cost = rows.filter((row) => row.events > 0);
    const amount = cost.length && cost.every((row) => row.cost_usd_est != null)
      ? "$" + cost.reduce((total, row) => total + (row.cost_usd_est ?? 0), 0).toFixed(3) : "—";
    detail.replaceChildren(
      this.el("p", `${low}${high === low ? "" : ` — ${high}`} · ${rows.length && this.report?.coverage.state !== "unknown" ? compact(sum) + " новых токенов" : "нет данных"}`),
      this.el("p", `Запросы · ${requests} · эквивалент ${amount}`),
      this.button("Открыть отчёт", () => {
        const agent = this.kind();
        this.openUsage({ scope: this.scope, period: { from: low, to: addDays(high, 1) },
          filters: { agent: agent ? [agent] : [], model: this.model ? [this.model] : [], session_ids: [], project_ids: [] } });
      }),
      this.button("Сбросить выбор", () => {
        this.startSelection = this.endSelection = "";
        this.paintSelection();
      }));
  }
}
