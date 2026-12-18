/**
 * CLI limits in the companion. AConsole pages send what the daemon reports; the companion keeps
 * the freshest row of each agent, so a closed project still shows its last known windows.
 */

export interface LimitWindow {
  readonly label: string;
  readonly used: number;
  readonly resetsAt: number | null;
}

export interface LimitRow {
  readonly profile: string;
  readonly status: string;
  readonly windows: readonly LimitWindow[];
  /** When the daemon saw these windows, epoch seconds. */
  readonly updatedAt: number | null;
}

/** A row as the companion keeps it: when a page last confirmed it, epoch milliseconds. */
export interface KeptLimit extends LimitRow {
  readonly seenAt: number;
}

export const LIMITS_KEY = "limits";
export const SHOWN_KEY = "limitsShown";
export const FOLDED_KEY = "limitsFolded";
/** Rows nobody confirmed for this long are dropped. */
const FORGET_MS = 8 * 24 * 3600 * 1000;

const text = (value: unknown, limit: number): value is string => typeof value === "string" && value.length <= limit;
const stamp = (value: unknown): value is number | null => value === null || (typeof value === "number" && Number.isFinite(value));

export function limitRows(raw: unknown): LimitRow[] | null {
  if (!Array.isArray(raw) || raw.length > 64) return null;
  const rows: LimitRow[] = [];
  for (const item of raw as unknown[]) {
    if (typeof item !== "object" || item === null) return null;
    const row = item as Record<string, unknown>;
    if (!text(row["profile"], 200) || !text(row["status"], 40) || !stamp(row["updatedAt"])) return null;
    const windows = row["windows"];
    if (!Array.isArray(windows) || windows.length > 16) return null;
    for (const window of windows as unknown[]) {
      const w = window as Record<string, unknown> | null;
      if (w === null || typeof w !== "object" || !text(w["label"], 40) || typeof w["used"] !== "number"
        || !stamp(w["resetsAt"])) return null;
    }
    rows.push(item as LimitRow);
  }
  return rows;
}

/** New rows replace kept ones unless they know less: a waiting row never hides known windows. */
export function merge(kept: Readonly<Record<string, KeptLimit>>, rows: readonly LimitRow[], now: number): Record<string, KeptLimit> {
  const next: Record<string, KeptLimit> = {};
  for (const [profile, row] of Object.entries(kept)) {
    if (now - row.seenAt < FORGET_MS) next[profile] = row;
  }
  for (const row of rows) {
    const old = next[row.profile];
    if (old !== undefined && row.windows.length === 0 && old.windows.length > 0) {
      next[row.profile] = { ...old, seenAt: now };
      continue;
    }
    if (old !== undefined && (old.updatedAt ?? 0) > (row.updatedAt ?? 0) && old.windows.length > 0) {
      next[row.profile] = { ...old, seenAt: now };
      continue;
    }
    next[row.profile] = { ...row, seenAt: now };
  }
  return next;
}

/** Windows whose reset has passed say nothing about now. */
export function open(row: LimitRow, now: number): LimitWindow[] {
  return row.windows.filter((window) => window.resetsAt === null || window.resetsAt * 1000 > now);
}

export function tightest(rows: readonly LimitRow[], now: number): number | null {
  let top: number | null = null;
  for (const row of rows) for (const window of open(row, now)) top = Math.max(top ?? 0, window.used);
  return top;
}

export function severity(used: number): "normal" | "warning" | "critical" {
  if (used >= 90) return "critical";
  return used >= 75 ? "warning" : "normal";
}

const COLORS = { normal: "#4fce8f", warning: "#f0b429", critical: "#ff6b6b" } as const;

function span(seconds: number): string {
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} мин`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} ч ${minutes % 60} мин`;
  return `${Math.floor(hours / 24)} д ${hours % 24} ч`;
}

function css(element: HTMLElement, rules: string): HTMLElement {
  element.style.cssText = rules;
  return element;
}

const NOTES: Readonly<Record<string, string>> = {
  waiting: "Ждём первые данные от CLI…",
  unavailable: "Аккаунт не сообщает лимиты",
  unsupported: "У этого CLI нет лимитов",
};

/** The list of agents with a bar per window; the same in the popup and on the sites. */
export function renderLimits(doc: Document, rows: readonly KeptLimit[], now: number): HTMLElement {
  const list = css(doc.createElement("div"), "display:flex;flex-direction:column;gap:10px");
  if (rows.length === 0) {
    const empty = css(doc.createElement("p"), "margin:0;color:#a5b4c7");
    empty.textContent = "Лимитов пока нет. Откройте проект в AConsole и запустите Claude, Codex или OpenCode.";
    list.append(empty);
    return list;
  }
  for (const row of [...rows].sort((a, b) => a.profile.localeCompare(b.profile))) {
    const item = css(doc.createElement("section"), "display:flex;flex-direction:column;gap:6px");
    const head = css(doc.createElement("div"), "display:flex;justify-content:space-between;gap:8px;align-items:baseline");
    const name = css(doc.createElement("strong"), "font-weight:650");
    name.textContent = row.profile;
    const age = css(doc.createElement("span"), "color:#7d8ba0;font-size:11px");
    const seen = row.updatedAt ?? row.seenAt / 1000;
    age.textContent = now / 1000 - seen > 120 ? `${span(now / 1000 - seen)} назад` : "сейчас";
    age.title = new Date(seen * 1000).toLocaleString();
    head.append(name, age);
    item.append(head);
    const windows = open(row, now);
    if (windows.length === 0) {
      const note = css(doc.createElement("p"), "margin:0;color:#a5b4c7;font-size:12px");
      note.textContent = NOTES[row.status] ?? NOTES["waiting"] ?? "";
      item.append(note);
    }
    for (const window of windows) {
      const left = Math.round(Math.max(0, Math.min(100, 100 - window.used)));
      const line = css(doc.createElement("div"), "display:grid;grid-template-columns:auto 1fr auto;gap:2px 8px;font-size:12px");
      const label = css(doc.createElement("span"), "color:#cbd5e1");
      label.textContent = window.label;
      const reset = css(doc.createElement("span"), "color:#7d8ba0");
      if (window.resetsAt !== null) reset.textContent = `сброс через ${span(window.resetsAt - now / 1000)}`;
      const value = css(doc.createElement("span"), `color:${COLORS[severity(window.used)]};font-weight:650`);
      value.textContent = `${left}% осталось`;
      const bar = css(doc.createElement("div"), "grid-column:1/-1;height:6px;border-radius:999px;background:rgb(255 255 255 / 8%);overflow:hidden");
      bar.setAttribute("role", "meter");
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      bar.setAttribute("aria-valuenow", String(left));
      bar.setAttribute("aria-label", `${row.profile} ${window.label}`);
      bar.append(css(doc.createElement("span"),
        `display:block;height:100%;width:${left}%;border-radius:inherit;background:${COLORS[severity(window.used)]}`));
      line.append(label, reset, value, bar);
      item.append(line);
    }
    list.append(item);
  }
  return list;
}

export function keptRows(raw: unknown): KeptLimit[] {
  return typeof raw === "object" && raw !== null ? Object.values(raw as Record<string, KeptLimit>) : [];
}
