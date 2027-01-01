import type { FixChoice } from "../contracts/finding_fix";
import type { FindingItem } from "../contracts/project_state";

/** The filters every list, chart, map and bulk fix of Diagnostics share. */
export interface DiagnosticsFilters {
  readonly severity: string;
  readonly extension: string;
  readonly check_id: string;
  readonly rule: string;
  readonly path: string;
  readonly search: string;
  readonly since_start: boolean;
  /** The role of the file in the code index: ``source``, ``test``, ``ci``; empty for every file. */
  readonly role: string;
}

export type DiagnosticsSection = "problems" | "checks" | "fixes";
export type ProblemsMode = "chart" | "list" | "visual";
export type GroupBy = "rule" | "file" | "check";

export const NO_FILTERS: DiagnosticsFilters = {
  severity: "", extension: "", check_id: "", rule: "", path: "", search: "", since_start: false, role: "",
};

/**
 * One owner of what Diagnostics shows: section, filters, view, grouping and the
 * chosen finding. Views read it and ask it for changes; it tells them all.
 */
export class DiagnosticsStore {
  section: DiagnosticsSection = "problems";
  mode: ProblemsMode = savedMode();
  groupBy: GroupBy = "rule";
  filters: DiagnosticsFilters = NO_FILTERS;
  selected: FindingItem | null = null;
  batch: string | null = null;
  runsFailed = false;
  /** Where a batch was started from, to go back to it from the batch. */
  origin: { readonly batch: string; readonly filters: DiagnosticsFilters; readonly mode: ProblemsMode;
    readonly groupBy: GroupBy } | null = null;
  private readonly listeners = new Set<(what: string) => void>();

  subscribe(listener: (what: string) => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  setSection(section: DiagnosticsSection): void {
    if (section === this.section) return;
    this.section = section;
    this.emit("section");
  }

  setMode(mode: ProblemsMode): void {
    if (mode === this.mode) return;
    this.mode = mode;
    try {
      globalThis.localStorage?.setItem(MODE_KEY, mode);
    } catch { /* A private window keeps no choice. */ }
    this.emit("mode");
  }

  setGroupBy(groupBy: GroupBy): void {
    if (groupBy === this.groupBy) return;
    this.groupBy = groupBy;
    this.emit("filters");
  }

  /** Change some filters; the list mode follows when ``toList`` (a chart or the map was used). */
  setFilters(change: Partial<DiagnosticsFilters>, toList = false): void {
    const next = { ...this.filters, ...change };
    const same = (Object.keys(next) as (keyof DiagnosticsFilters)[])
      .every((key) => next[key] === this.filters[key]);
    if (!same) {
      this.filters = next;
      this.selected = null;
    }
    if (toList) this.mode = "list";
    this.section = "problems";
    this.emit("filters");
  }

  select(item: FindingItem | null): void {
    this.selected = item;
    this.emit("selected");
  }

  openBatch(batch: string | null): void {
    this.batch = batch;
    this.section = "fixes";
    this.emit("section");
  }

  /** The filters as the parameters of ``analysis.findings`` and ``analysis.groups``. */
  query(extra: Partial<DiagnosticsFilters> = {}): DiagnosticsFilters {
    return { ...this.filters, ...extra };
  }

  choice(extra: Partial<DiagnosticsFilters> = {}): FixChoice {
    const filters = this.query(extra);
    return {
      path: filters.path, rule: filters.rule, severity: filters.severity,
      extension: filters.extension, check_id: filters.check_id, search: filters.search,
      since_start: filters.since_start, role: filters.role,
    };
  }

  active(): readonly (readonly [keyof DiagnosticsFilters, string])[] {
    const found: [keyof DiagnosticsFilters, string][] = [];
    const { severity, extension, check_id, rule, path, search, since_start } = this.filters;
    if (severity) found.push(["severity", SEVERITY_WORDS[severity] ?? severity]);
    if (extension) found.push(["extension", `Анализатор: ${extension}`]);
    if (check_id) found.push(["check_id", `Проверка: ${check_id}`]);
    if (rule) found.push(["rule", `Правило: ${rule}`]);
    if (path) found.push(["path", `Путь: ${path}`]);
    if (search) found.push(["search", `Поиск: ${search}`]);
    if (since_start) found.push(["since_start", "Новые в сессии"]);
    return found;
  }

  /** Back to the choice a batch was started from: its filters, view and grouping. */
  backToOrigin(): void {
    const origin = this.origin;
    if (origin === null) return;
    this.filters = origin.filters;
    this.mode = origin.mode;
    this.groupBy = origin.groupBy;
    this.selected = null;
    this.section = "problems";
    this.emit("filters");
  }

  private emit(what: string): void {
    for (const listener of [...this.listeners]) listener(what);
  }
}

export const SEVERITY_WORDS: Readonly<Record<string, string>> = {
  error: "Ошибки", warning: "Предупреждения", info: "Заметки",
};

const MODE_KEY = "aconsole.diagnostics.mode";

/** Restore the last view; the list is the first-visit default. */
function savedMode(): ProblemsMode {
  try {
    const saved = globalThis.localStorage?.getItem(MODE_KEY);
    return saved === "list" || saved === "visual" || saved === "chart" ? saved : "list";
  } catch {
    return "list";
  }
}
