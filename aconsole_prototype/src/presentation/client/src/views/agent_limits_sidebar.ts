import type { CliQuotaWindow, RunningCliLimits } from "../contracts/cli_limits";
import type { WsClient } from "../transport/ws_client";

const statusText = {
  waiting: "Ожидаем данные о лимитах…",
  unavailable: "Лимиты аккаунта недоступны",
  unsupported: "Этот CLI не передаёт лимиты",
};

export type LimitCounter = "remaining" | "used";
export type LimitSeverity = "normal" | "warning" | "critical";

/** Display preferences. Thresholds are always stored as percent used. */
export interface LimitDisplay {
  counter: LimitCounter;
  warnAt: number;
  criticalAt: number;
  colors: Record<LimitSeverity, string>;
  pulse: boolean;
}

export const DEFAULT_LIMIT_DISPLAY: LimitDisplay = {
  counter: "remaining",
  warnAt: 75,
  criticalAt: 90,
  colors: { normal: "#989da6", warning: "#f0b429", critical: "#ff6b6b" },
  pulse: true,
};

const DISPLAY_KEY = "aconsole.limits.display";
const FOLD_KEY = "aconsole.limits.folded";
/** Sent on the window when the display settings change. */
const DISPLAY_EVENT = "aconsole:limits-display";
const STALE_S = 180;

export function severityOf(used: number, display: LimitDisplay): LimitSeverity {
  if (used >= display.criticalAt) return "critical";
  if (used >= display.warnAt) return "warning";
  return "normal";
}

const RANK: Record<LimitSeverity, number> = { normal: 0, warning: 1, critical: 2 };

function worst(windows: readonly CliQuotaWindow[]): CliQuotaWindow | undefined {
  return windows.reduce<CliQuotaWindow | undefined>(
    (top, w) => (top === undefined || w.used_percent > top.used_percent ? w : top), undefined);
}

function clampPercent(value: number): number {
  return Math.min(100, Math.max(0, Math.round(value)));
}

function shown(window: CliQuotaWindow, counter: LimitCounter): number {
  const value = counter === "used" ? window.used_percent : 100 - window.used_percent;
  return Math.round(Math.min(100, Math.max(0, value)) * 10) / 10;
}

function duration(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return minutes % 60 ? `${hours} ч ${minutes % 60} мин` : `${hours} ч`;
  const days = Math.floor(hours / 24);
  return hours % 24 ? `${days} д ${hours % 24} ч` : `${days} д`;
}

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

function loadDisplay(): LimitDisplay {
  try {
    const raw = JSON.parse(storage()?.getItem(DISPLAY_KEY) ?? "null") as Partial<LimitDisplay> | null;
    if (raw === null || typeof raw !== "object") return structuredClone(DEFAULT_LIMIT_DISPLAY);
    return {
      counter: raw.counter === "used" ? "used" : "remaining",
      warnAt: typeof raw.warnAt === "number" ? clampPercent(raw.warnAt) : DEFAULT_LIMIT_DISPLAY.warnAt,
      criticalAt: typeof raw.criticalAt === "number"
        ? clampPercent(raw.criticalAt) : DEFAULT_LIMIT_DISPLAY.criticalAt,
      colors: { ...DEFAULT_LIMIT_DISPLAY.colors, ...(raw.colors ?? {}) },
      pulse: raw.pulse !== false,
    };
  } catch {
    return structuredClone(DEFAULT_LIMIT_DISPLAY);
  }
}

interface FoldState { all: boolean; agents: string[] }

function loadFold(): FoldState {
  try {
    const raw = JSON.parse(storage()?.getItem(FOLD_KEY) ?? "null") as Partial<FoldState> | null;
    return { all: raw?.all === true, agents: Array.isArray(raw?.agents) ? raw.agents : [] };
  } catch {
    return { all: false, agents: [] };
  }
}

let sidebars = 0;

/**
 * Quotas belong to the CLI account, not to one session: two Claude sessions
 * draw on the same 5h window. Rows are merged per profile and the freshest
 * row that carries windows speaks for the agent.
 */
export interface AgentLimits {
  readonly profile_id: string;
  readonly session_ids: readonly string[];
  readonly status: RunningCliLimits["status"];
  readonly windows: readonly CliQuotaWindow[];
  readonly updated_at: number | null;
}

export function groupByAgent(rows: readonly RunningCliLimits[]): AgentLimits[] {
  const groups = new Map<string, RunningCliLimits[]>();
  for (const row of rows) {
    const list = groups.get(row.profile_id) ?? [];
    list.push(row);
    groups.set(row.profile_id, list);
  }
  return [...groups].map(([profile, list]) => {
    const score = (row: RunningCliLimits): number =>
      (row.windows.length > 0 ? 1e12 : 0) + (row.updated_at ?? 0);
    const best = list.reduce((top, row) => (score(row) > score(top) ? row : top));
    return {
      profile_id: profile,
      session_ids: list.map((row) => row.session_id),
      status: best.status,
      windows: best.windows,
      updated_at: best.updated_at,
    };
  });
}

export class AgentLimitsSidebar {
  private readonly content: HTMLElement;
  private readonly summary: HTMLButtonElement;
  private readonly toggle: HTMLButtonElement;
  private readonly counterLabel: HTMLElement;
  private readonly settings: HTMLFormElement;
  private readonly follow: () => void;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly unsubscribe: () => void;
  private readonly doc: Document;
  private pending = false;
  private disposed = false;
  private rendered = "";
  private rows: readonly RunningCliLimits[] = [];
  private display: LimitDisplay = loadDisplay();
  private fold: FoldState = loadFold();

  constructor(
    private readonly host: HTMLElement,
    private readonly client: WsClient,
    private readonly sessionTitle: (id: string) => string | undefined,
    private readonly onRows: (rows: readonly RunningCliLimits[]) => void = () => {},
  ) {
    this.doc = host.ownerDocument;
    host.setAttribute("aria-label", "Лимиты CLI");

    const head = this.el("header", "agent-limits-head");
    this.toggle = this.el("button", "agent-limits-toggle");
    this.toggle.type = "button";
    const body = `agent-limits-body-${++sidebars}`;
    this.toggle.setAttribute("aria-controls", body);
    const title = this.el("h2");
    title.textContent = "Лимиты";
    this.summary = this.el("button", "agent-limits-summary");
    this.summary.type = "button";
    this.summary.title = "Развернуть лимиты";
    this.summary.setAttribute("aria-label", this.summary.title);
    this.summary.setAttribute("aria-controls", body);
    this.counterLabel = this.el("span", "agent-limits-counter");
    this.toggle.append(title, this.counterLabel, this.el("span", "agent-limits-chevron"));
    const flip = (): void => {
      this.fold.all = !this.fold.all;
      this.saveFold();
      this.redraw();
    };
    this.toggle.addEventListener("click", flip);
    this.summary.addEventListener("click", () => {
      flip();
      this.toggle.focus({ preventScroll: true });
    });

    head.append(this.toggle, this.summary);

    this.settings = this.el("form", "agent-limits-settings");
    this.buildSettings();

    this.content = this.el("div", "agent-limits-content");
    this.content.id = body;
    host.append(head, this.content);
    this.follow = () => {
      if (storage() === null) return;
      this.display = loadDisplay();
      this.applyColors();
      this.rendered = "";
      this.redraw();
    };
    window.addEventListener(DISPLAY_EVENT, this.follow);
    this.applyColors();
    this.syncFold();
    this.message("Подключение…");

    this.unsubscribe = client.onState((state) => {
      if (state === "open") void this.refresh();
      else this.message("Подключение…");
    });
    this.timer = setInterval(() => { void this.refresh(); }, 2500);
    void this.refresh();
  }

  /** Settings → Limits shows this form; every sidebar of the window follows its changes. */
  mountSettings(host: HTMLElement): void {
    this.fillSettings();
    host.append(this.settings);
  }

  dispose(): void {
    this.disposed = true;
    window.removeEventListener(DISPLAY_EVENT, this.follow);
    this.settings.remove();
    clearInterval(this.timer);
    this.unsubscribe();
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  private async refresh(): Promise<void> {
    if (this.pending || this.disposed || this.client.state !== "open") return;
    this.pending = true;
    try {
      const rows = await this.client.request("pty.runningLimits", {}) as readonly RunningCliLimits[];
      if (this.disposed || this.client.state !== "open") return;
      this.rows = rows;
      this.onRows(rows);
      this.redraw();
    } catch {
      if (!this.disposed && this.client.state === "open") this.message("Не удалось загрузить лимиты CLI");
    } finally {
      this.pending = false;
    }
  }

  /** Re-render only when data, settings, fold state or the minute changes. */
  private redraw(): void {
    const rows = groupByAgent(this.rows);
    this.syncFold();
    if (rows.length === 0) {
      this.message("Нет запущенных агентов CLI");
      return;
    }
    const titles = rows.map((row) => this.sessionsText(row));
    const minute = Math.floor(Date.now() / 60_000);
    const key = JSON.stringify([rows, titles, this.display, this.fold, minute]);
    if (key === this.rendered) return;
    this.rendered = key;
    this.renderSummary(rows);
    const focused = this.doc.activeElement;
    const focus = focused && this.content.contains(focused) ? focused.getAttribute("data-profile") : null;
    const scroll = this.content.scrollTop;
    this.content.replaceChildren(...rows.map((row, i) => this.renderAgent(row, titles[i])));
    if (focus) {
      this.content.querySelector<HTMLElement>(`[data-profile="${CSS.escape(focus)}"]`)?.focus({ preventScroll: true });
    }
    this.content.scrollTop = scroll;
  }

  private syncFold(): void {
    this.host.dataset.collapsed = String(this.fold.all);
    this.toggle.setAttribute("aria-expanded", String(!this.fold.all));
    this.content.hidden = this.fold.all;
    this.summary.setAttribute("aria-expanded", String(!this.fold.all));
  }

  private message(text: string): void {
    if (this.rendered === text) return;
    this.counterLabel.hidden = true;
    this.summary.replaceChildren();
    this.summary.setAttribute("aria-label", this.summary.title);
    this.host.dataset.severity = "normal";
    this.rendered = text;
    const state = this.el("p", "agent-limit-note");
    state.textContent = text;
    this.content.replaceChildren(state);
  }

  private sessionsText(row: AgentLimits): string | undefined {
    if (row.session_ids.length > 1) return `Сессий · ${row.session_ids.length}`;
    const id = row.session_ids[0];
    return id === undefined ? undefined : this.sessionTitle(id);
  }

  /** Show the tightest window per agent when the whole card is folded. */
  private renderSummary(rows: readonly AgentLimits[]): void {
    this.counterLabel.textContent = this.modeLabel;
    this.counterLabel.hidden = !rows.some((row) => row.windows.length > 0);
    const chips: HTMLElement[] = [];
    let top: LimitSeverity = "normal";
    for (const row of rows) {
      const tight = worst(row.windows);
      if (tight === undefined) continue;
      const severity = severityOf(tight.used_percent, this.display);
      if (RANK[severity] > RANK[top]) top = severity;
      if (!this.fold.all) continue;
      const chip = this.el("span", "agent-limit-chip");
      chip.dataset.severity = severity;
      const profile = this.el("span");
      profile.textContent = row.profile_id;
      const amount = this.el("strong");
      amount.textContent = this.percent(tight);
      chip.append(profile, amount);
      chip.title = `${row.profile_id}: ${tight.label} ${this.valueText(tight)}`;
      chips.push(chip);
    }
    this.summary.replaceChildren(...chips);
    this.summary.setAttribute("aria-label", [this.summary.title, ...chips.map((chip) => chip.title)].join(". "));
    this.host.dataset.severity = top;
  }

  private get modeLabel(): string {
    return this.display.counter === "used" ? "Потрачено" : "Осталось";
  }

  private percent(window: CliQuotaWindow): string {
    return `${shown(window, this.display.counter).toLocaleString("ru")}%`;
  }

  private valueText(window: CliQuotaWindow): string {
    return `${this.modeLabel} ${this.percent(window)}`;
  }

  private renderAgent(row: AgentLimits, title: string | undefined): HTMLElement {
    const folded = this.fold.agents.includes(row.profile_id);
    const agent = this.el("div", "agent-limit");
    const tight = worst(row.windows);
    agent.dataset.severity = tight === undefined ? "none" : severityOf(tight.used_percent, this.display);
    agent.dataset.folded = String(folded);
    agent.dataset.pulse = String(this.display.pulse);

    const head = this.el("button", "agent-limit-head");
    head.type = "button";
    head.setAttribute("aria-expanded", String(!folded));
    const name = this.el("strong");
    head.dataset.profile = row.profile_id;
    name.textContent = row.profile_id;
    name.title = row.profile_id;
    head.append(this.el("span", "agent-limit-dot"), name);
    if (title) {
      const session = this.el("span", "agent-limit-session");
      session.textContent = title;
      session.title = row.session_ids.map((id) => this.sessionTitle(id) ?? id).join("\n");
      head.append(session);
    }
    if (folded && tight !== undefined) {
      const minis = this.el("span", "agent-limit-minis");
      minis.title = row.windows.map((w) => `${w.label}: ${this.valueText(w)}`).join(" · ");
      for (const window of row.windows) {
        const mini = this.el("span", "agent-limit-mini");
        mini.dataset.severity = severityOf(window.used_percent, this.display);
        const fill = this.el("span");
        fill.style.width = `${shown(window, this.display.counter)}%`;
        mini.append(fill);
        minis.append(mini);
      }
      const value = this.el("span", "agent-limit-chip");
      value.dataset.severity = severityOf(tight.used_percent, this.display);
      value.textContent = this.percent(tight);
      value.title = `${tight.label}: ${this.valueText(tight)}`;
      minis.append(value);
      head.append(minis);
    }
    head.addEventListener("click", () => {
      const agents = new Set(this.fold.agents);
      if (agents.has(row.profile_id)) agents.delete(row.profile_id);
      else agents.add(row.profile_id);
      this.fold.agents = [...agents];
      this.saveFold();
      this.redraw();
    });
    agent.append(head);
    if (folded) return agent;

    const body = this.el("div", "agent-limit-body");
    if (row.status !== "ready" && row.windows.length === 0) {
      const note = this.el("p", "agent-limit-note");
      note.textContent = statusText[row.status];
      body.append(note);
    }
    for (const window of row.windows) body.append(this.renderWindow(row, window));
    if (row.updated_at !== null && Date.now() / 1000 - row.updated_at > STALE_S) {
      const stale = this.el("p", "agent-limit-note agent-limit-stale");
      stale.textContent = `Обновлено ${duration(Date.now() / 1000 - row.updated_at)} назад`;
      body.append(stale);
    }
    agent.append(body);
    return agent;
  }

  private renderWindow(row: AgentLimits, window: CliQuotaWindow): HTMLElement {
    const item = this.el("div", "agent-limit-window");
    const severity = severityOf(window.used_percent, this.display);
    item.dataset.severity = severity;
    const label = this.el("span", "agent-limit-label");
    label.textContent = window.label;
    label.title = window.label;
    const value = this.el("span", "agent-limit-value");
    // Each number retains its meaning when read independently of the column header.
    const mode = this.el("span", "sr-only");
    mode.textContent = `${this.modeLabel} `;
    value.append(mode, this.percent(window));
    const bar = this.el("div", "agent-limit-bar");
    const fill = this.el("span");
    fill.style.width = `${shown(window, this.display.counter)}%`;
    bar.append(fill);
    bar.setAttribute("role", "meter");
    bar.setAttribute("aria-valuemin", "0");
    bar.setAttribute("aria-valuemax", "100");
    bar.setAttribute("aria-valuenow", String(shown(window, this.display.counter)));
    bar.setAttribute("aria-label", `${row.profile_id} ${window.label}`);
    bar.setAttribute("aria-valuetext", this.valueText(window));
    const reset = this.el("time");
    if (window.resets_at !== null) {
      const date = new Date(window.resets_at * 1000);
      if (Number.isFinite(date.getTime())) {
        reset.dateTime = date.toISOString();
        const seconds = window.resets_at - Date.now() / 1000;
        reset.textContent = seconds > 0 ? `Сброс через ${duration(seconds)}` : "Ожидаем сброс";
        reset.title = date.toLocaleString("ru", {
          weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
        });
      }
    }
    item.append(label, reset, value, bar);
    return item;
  }

  private saveFold(): void {
    storage()?.setItem(FOLD_KEY, JSON.stringify(this.fold));
  }

  private saveDisplay(): void {
    storage()?.setItem(DISPLAY_KEY, JSON.stringify(this.display));
    this.applyColors();
    window.dispatchEvent(new Event(DISPLAY_EVENT));
    this.redraw();
  }

  private applyColors(): void {
    for (const severity of ["normal", "warning", "critical"] as const) {
      this.host.style.setProperty(`--limit-${severity}`, this.display.colors[severity]);
    }
  }

  // ---- settings popover -------------------------------------------------

  private readonly inputs: {
    counter?: HTMLSelectElement; warn?: HTMLInputElement; critical?: HTMLInputElement;
    warnLabel?: HTMLElement; criticalLabel?: HTMLElement; pulse?: HTMLInputElement;
    colors: Partial<Record<LimitSeverity, HTMLInputElement>>;
  } = { colors: {} };

  private buildSettings(): void {
    const form = this.settings;
    form.addEventListener("submit", (event) => { event.preventDefault(); });

    const counter = this.el("select");
    for (const [value, text] of [["remaining", "Остаток"], ["used", "Расход"]] as const) {
      const option = this.el("option");
      option.value = value;
      option.textContent = text;
      counter.append(option);
    }
    counter.addEventListener("change", () => {
      this.display.counter = counter.value === "used" ? "used" : "remaining";
      this.saveDisplay();
      this.fillSettings();
    });

    const threshold = (key: "warnAt" | "criticalAt"): HTMLInputElement => {
      const input = this.el("input");
      input.type = "number";
      input.min = "0";
      input.max = "100";
      input.step = "1";
      input.addEventListener("change", () => {
        const typed = clampPercent(Number(input.value));
        this.display[key] = this.display.counter === "used" ? typed : 100 - typed;
        if (this.display.warnAt > this.display.criticalAt) {
          if (key === "warnAt") this.display.criticalAt = this.display.warnAt;
          else this.display.warnAt = this.display.criticalAt;
        }
        this.saveDisplay();
        this.fillSettings();
      });
      return input;
    };
    const warn = threshold("warnAt");
    const critical = threshold("criticalAt");

    const field = (text: string | HTMLElement, control: HTMLElement): HTMLLabelElement => {
      const label = this.el("label");
      const caption = typeof text === "string" ? this.el("span") : text;
      if (typeof text === "string") caption.textContent = text;
      label.append(caption, control);
      return label;
    };

    const colors = this.el("div", "agent-limits-colors");
    const labels = { normal: "Норма", warning: "Предупреждение", critical: "Критический" };
    for (const severity of ["normal", "warning", "critical"] as const) {
      const input = this.el("input");
      input.type = "color";
      input.title = labels[severity];
      input.setAttribute("aria-label", labels[severity]);
      input.addEventListener("input", () => {
        this.display.colors[severity] = input.value;
        this.saveDisplay();
      });
      this.inputs.colors[severity] = input;
      colors.append(field(labels[severity], input));
    }

    const pulse = this.el("input");
    pulse.type = "checkbox";
    pulse.addEventListener("change", () => {
      this.display.pulse = pulse.checked;
      this.saveDisplay();
    });
    const pulseLabel = this.el("label", "agent-limits-check");
    const pulseText = this.el("span");
    pulseText.textContent = "Пульсация при критическом уровне";
    pulseLabel.append(pulse, pulseText);

    const reset = this.el("button");
    reset.type = "button";
    reset.textContent = "Вернуть исходные настройки";
    reset.addEventListener("click", () => {
      this.display = structuredClone(DEFAULT_LIMIT_DISPLAY);
      this.saveDisplay();
      this.fillSettings();
    });

    const warnLabel = this.el("span");
    const criticalLabel = this.el("span");
    Object.assign(this.inputs, { counter, warn, critical, warnLabel, criticalLabel, pulse });
    form.append(
      field("На шкале", counter),
      field(warnLabel, warn),
      field(criticalLabel, critical),
      colors,
      pulseLabel,
      reset,
    );
  }

  private fillSettings(): void {
    const { counter, warn, critical, warnLabel, criticalLabel, pulse, colors } = this.inputs;
    const used = this.display.counter === "used";
    if (counter) counter.value = this.display.counter;
    if (warnLabel) warnLabel.textContent = used ? "Предупреждение при расходе от, %" : "Предупреждение при остатке до, %";
    if (criticalLabel) criticalLabel.textContent = used ? "Критический расход от, %" : "Критический остаток до, %";
    if (warn) warn.value = String(used ? this.display.warnAt : 100 - this.display.warnAt);
    if (critical) critical.value = String(used ? this.display.criticalAt : 100 - this.display.criticalAt);
    if (pulse) pulse.checked = this.display.pulse;
    for (const severity of ["normal", "warning", "critical"] as const) {
      const input = colors[severity];
      if (input) input.value = this.display.colors[severity];
    }
  }
}
