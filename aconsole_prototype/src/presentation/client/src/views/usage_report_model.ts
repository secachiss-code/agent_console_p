/**
 * The answer of ``usage.read`` and the plain rules the Tokens panel applies to it.
 *
 * Every figure comes from the server; the panel only chooses the slice (period,
 * interval, filters), sorts rows and says how certain a figure is.
 */

export type UsageScope = "session" | "project" | "all";
export type UsageStep = "day" | "month" | "year";
export type GroupKind = "agent" | "model" | "session" | "project";

export interface UsageCounters {
  readonly events: number;
  readonly cost_usd_est?: number | null;
  readonly requests: number;
  readonly fresh: number;
  readonly cache_write: number;
  readonly cache_read: number;
  readonly output: number;
  readonly new: number;
  readonly full: number;
  readonly cache_read_pct: number | null;
  readonly requests_incomplete: boolean;
  readonly known: boolean;
}
export interface UsageInterval extends UsageCounters {
  readonly key: string;
  readonly from_ms: number;
  readonly to_ms: number;
}
export interface UsageGroup extends UsageCounters { readonly id: string }
export interface UsageSource {
  readonly project_id: string;
  readonly agent: string;
  readonly provider_session_id: string;
  readonly work_session_id: string;
  readonly state: "read" | "waiting" | "reading" | "rotated" | "unavailable" | "unlinked";
  readonly detail: string;
}
export interface UsageCoverage {
  readonly state: "complete" | "partial" | "unknown";
  readonly as_of_ms: number;
  readonly sources: readonly UsageSource[];
  readonly missing_projects: readonly { readonly project_id: string; readonly reason: string }[];
  readonly requests_incomplete: boolean;
  readonly notes: readonly string[];
}
export interface UsagePeriod { readonly from: string; readonly to: string }
export interface UsageSlice { readonly scope: UsageScope; readonly period: UsagePeriod; readonly filters: UsageFilters }
export interface UsageDelivery {
  readonly mode: "compact" | "full";
  readonly tool: string;
  readonly answers: number;
  readonly bytes: number;
  readonly truncated: number;
  readonly unchanged?: number;
}
/** Prompt cache counters of exact requests; ``r_tokens`` and ``r_requests`` are percents. */
export interface CacheCounters {
  readonly requests: number;
  readonly with_read: number;
  readonly fresh: number;
  readonly cache_write: number;
  readonly cache_read: number;
  readonly output: number;
  readonly input: number;
  readonly r_tokens: number | null;
  readonly r_requests: number | null;
}
export interface UsageCache extends Partial<CacheCounters> {
  readonly known: boolean;
  readonly diagnosed?: number;
  readonly inconsistent?: number;
  readonly causes?: readonly (CacheCounters & { readonly cause: string; readonly origin: string })[];
  readonly gaps?: readonly (CacheCounters & { readonly gap: string })[];
  readonly models?: readonly (CacheCounters & { readonly model: string })[];
  readonly ttl_writes?: { readonly "5m": number | null; readonly "1h": number | null };
  readonly warming?: { readonly requests: number; readonly known: boolean };
}
export interface LocalCacheStats {
  readonly available: boolean;
  readonly entries: number;
  readonly bytes: number;
  readonly capacity: number;
  readonly ttl_s: number;
  readonly hits: number;
  readonly misses: number;
  readonly expired: number;
  readonly evictions: number;
  readonly rejected: number;
}
export interface PlanUsage extends UsageCounters {
  readonly project_id: string;
  readonly plan_id: string | null;
  readonly plan_node_id: string | null;
  readonly attempt_no: number | null;
  readonly plan_title?: string | null;
  readonly node_title?: string | null;
}
export interface UsageReport {
  readonly scope: UsageScope;
  readonly tz: string;
  readonly bucket: UsageStep;
  readonly period: UsagePeriod & { readonly from_ms: number; readonly to_ms: number };
  readonly summary: UsageCounters;
  readonly series: readonly UsageInterval[];
  readonly breakdown: Readonly<Partial<Record<GroupKind, readonly UsageGroup[]>>>;
  readonly names: Readonly<Record<string, string>>;
  readonly coverage: UsageCoverage;
  readonly quota?: readonly { readonly profile_id: string; readonly window_kind: string;
    readonly used_percent: number; readonly resets_at_ms: number; readonly observed_at_ms: number;
    readonly severity: string }[];
  readonly plan_usage?: readonly PlanUsage[];
  readonly context?: { readonly deliveries: readonly UsageDelivery[] };
  readonly settings?: { readonly context_economy: boolean };
  readonly cache?: UsageCache;
  readonly local_cache?: LocalCacheStats;
}
export interface UsageEvent {
  readonly event_id: string;
  readonly at_ms: number;
  readonly session_id: string | null;
  readonly session_title: string | null;
  readonly project_id: string;
  readonly agent: string;
  readonly model: string;
  readonly fresh: number;
  readonly cache_write: number;
  readonly cache_read: number;
  readonly output: number;
  readonly requests_known: number | null;
  readonly attribution: "session" | "deleted" | "unattributed";
  readonly plan: "bound" | "unbound";
  readonly plan_id?: string | null;
  readonly plan_node_id?: string | null;
  readonly attempt_no?: number | null;
}
export interface UsageEventsPage {
  readonly events: readonly UsageEvent[];
  readonly next_cursor: string;
  readonly missing_projects: readonly { readonly project_id: string; readonly reason: string }[];
}
export interface UsageFilters {
  readonly agent: readonly string[];
  readonly model: readonly string[];
  readonly session_ids: readonly string[];
  readonly project_ids: readonly string[];
}
export type SortColumn = "key" | "requests" | "fresh" | "cache_write" | "cache_read" | "output"
  | "new" | "full";
export interface UsageSort { readonly column: SortColumn; readonly descending: boolean }

export const NO_FILTERS: UsageFilters = { agent: [], model: [], session_ids: [], project_ids: [] };
export const AGENTS: Readonly<Record<string, string>> = {
  claude: "Claude Code", codex: "Codex", opencode: "OpenCode",
};
const FILTER_OF: Readonly<Record<GroupKind, keyof UsageFilters>> = {
  agent: "agent", model: "model", session: "session_ids", project: "project_ids",
};
const MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

/** ``date`` (YYYY-MM-DD) moved by ``days`` calendar days. */
export function addDays(date: string, days: number): string {
  return new Date(Date.parse(`${date}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
}

/** Today's date in ``tz``. */
export function today(tz: string, now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit",
    day: "2-digit" }).format(now);
}

/** The last ``days`` calendar days, today included; ``to`` is exclusive. */
export function defaultPeriod(day: string, days = 30): UsagePeriod {
  return { from: addDays(day, 1 - days), to: addDays(day, 1) };
}

/** The dates of one chart interval, kept inside ``period``. */
export function intervalPeriod(key: string, step: UsageStep, period: UsagePeriod): UsagePeriod {
  let from = key;
  let to: string;
  if (step === "day") to = addDays(key, 1);
  else if (step === "month") {
    from = `${key}-01`;
    const [year, month] = key.split("-").map(Number);
    to = new Date(Date.UTC(year ?? 1970, month ?? 1, 1)).toISOString().slice(0, 10);
  } else {
    from = `${key}-01-01`;
    to = `${Number(key) + 1}-01-01`;
  }
  return { from: from < period.from ? period.from : from, to: to > period.to ? period.to : to };
}

export function toggleFilter(filters: UsageFilters, kind: GroupKind, id: string): UsageFilters {
  const name = FILTER_OF[kind];
  const current = filters[name];
  return { ...filters,
    [name]: current.includes(id) ? current.filter((item) => item !== id) : [...current, id] };
}

export function activeFilters(filters: UsageFilters): [GroupKind, string][] {
  return (Object.entries(FILTER_OF) as [GroupKind, keyof UsageFilters][])
    .flatMap(([kind, name]) => filters[name].map((id): [GroupKind, string] => [kind, id]));
}

export function sortRows<T extends UsageInterval>(rows: readonly T[], sort: UsageSort): T[] {
  const sign = sort.descending ? -1 : 1;
  return [...rows].sort((left, right) => {
    const a = left[sort.column];
    const b = right[sort.column];
    return sign * (typeof a === "number" && typeof b === "number" ? a - b : String(a).localeCompare(String(b)));
  });
}

export function compact(value: number): string {
  for (const [size, unit] of [[1e9, "млрд"], [1e6, "млн"], [1e3, "тыс"]] as const) {
    if (value >= size) {
      const scaled = value / size;
      return `${scaled.toLocaleString("ru", { maximumFractionDigits: scaled < 100 ? 1 : 0 })} ${unit}`;
    }
  }
  return value.toLocaleString("ru");
}

export const full = (value: number): string => value.toLocaleString("ru");

/** A token figure with its certainty: a dash when unknown, "учтено" when coverage is partial. */
export function tokens(value: number, summary: UsageCounters, coverage: UsageCoverage, short = true): string {
  if (!summary.known) return "—";
  const text = short ? compact(value) : full(value);
  return coverage.state === "partial" ? `учтено ${text}` : text;
}

/** The number of requests, marked when some rows hold an unknown number of them. */
export function requests(counters: UsageCounters): string {
  if (!counters.known) return "—";
  return counters.requests_incomplete ? `${full(counters.requests)} · неполно` : full(counters.requests);
}

export function periodName(key: string): string {
  const [year, month, day] = key.split("-");
  if (month === undefined) return key;
  const name = MONTHS[Number(month) - 1] ?? month;
  return day === undefined ? `${name} ${year}` : `${Number(day)} ${name} ${year}`;
}

export function groupName(kind: GroupKind, id: string, names: Readonly<Record<string, string>>): string {
  if (kind === "agent") return AGENTS[id] ?? id;
  if (kind === "model") return id;
  if (id === "") return "Без привязки к сессии";
  return names[id] ?? (kind === "project" ? `Проект ${id.slice(-6)}` : `Удалённая сессия ${id.slice(-6)}`);
}

/** The figures were known and are not any more: show that instead of old numbers. */
export function lostData(before: UsageReport | null, after: UsageReport): boolean {
  return before !== null && before.summary.known && !after.summary.known;
}

const STATE_NAMES: Readonly<Record<UsageSource["state"], string>> = {
  read: "прочитан", reading: "читается", waiting: "ждёт записи", rotated: "пробел после ротации",
  unavailable: "недоступен", unlinked: "не привязан",
};

/** "прочитан: 3, недоступен: 1": how many sources are in each state. */
export function sourceCounts(coverage: UsageCoverage): string {
  const counts = new Map<string, number>();
  for (const source of coverage.sources) counts.set(source.state, (counts.get(source.state) ?? 0) + 1);
  return [...counts].map(([state, count]) =>
    `${STATE_NAMES[state as UsageSource["state"]] ?? state}: ${count}`).join(", ") || "нет";
}

export function stateName(state: UsageSource["state"]): string {
  return STATE_NAMES[state] ?? state;
}

/** Answers of the project methods per detail: how many, how large on average, how many cut. */
export function deliveryModes(deliveries: readonly UsageDelivery[]): {
  readonly mode: UsageDelivery["mode"]; readonly answers: number; readonly bytes: number;
  readonly average: number; readonly truncated: number;
}[] {
  return (["compact", "full"] as const).map((mode) => {
    const own = deliveries.filter((item) => item.mode === mode);
    const answers = own.reduce((sum, item) => sum + item.answers, 0);
    const bytes = own.reduce((sum, item) => sum + item.bytes, 0);
    return { mode, answers, bytes, average: answers ? Math.round(bytes / answers) : 0,
      truncated: own.reduce((sum, item) => sum + item.truncated, 0) };
  }).filter((row) => row.answers > 0);
}
