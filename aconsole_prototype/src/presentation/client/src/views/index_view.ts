/**
 * Index view: show scoped code-index matches and the CI profile report.
 *
 * W14 keeps two result streams apart: the bounded search hits from I23 and the
 * normalized diagnostics from I18. A match always keeps its project-relative
 * path, symbol id, rank, and snippet; a finding always keeps its tool, rule,
 * severity, path, line, and message. The two sections are rendered as separate
 * lists, so a failed check never hides the matches and an empty search never
 * invents a diagnostic.
 *
 * Every request is bound to one project and one query through a monotonic
 * selection token. `select` starts a request and returns the token that must
 * accompany its response; `showResult` accepts that response only while the
 * token still owns the panel. A slow answer for an earlier project, an older
 * generation, another query/ref, or a foreign project is refused before any
 * DOM work and the current card stays intact.
 *
 * Navigation is scoped to the selected project. Each rendered match and each
 * diagnostic carries enough data for I24: `data-project-id`, `data-path`,
 * `data-line`/`data-line-start`, and an anchor whose fragment repeats the
 * path and inclusive line range. No file content is read here.
 *
 * The contract entry point is `renderQuality(results, report)`. The card
 * snippet form `renderIndexMatches(queryResult.items, queryResult.quality)`
 * is the same operation with the query attached to each search hit. Both are
 * O(N + B) over the search rows and report findings with O(N) DOM.
 */

export type CiRunStatus =
  | "passed"
  | "failed"
  | "timeout"
  | "queued"
  | "running"
  | "cancelled"
  | "unknown"
  | string;

/** Finding severity values from the I18 DTO. */
export type FindingSeverity = "error" | "warning" | "info" | string;

/** Finding categories from the I18 DTO. */
export type FindingCategory =
  | "syntax"
  | "typing"
  | "security"
  | "arch"
  | "complexity"
  | "lint"
  | string;

/** One bounded I23 search hit. Both snake_case and camelCase are accepted. */
export interface CodeSearchHit {
  readonly path?: string;
  readonly file_path?: string;
  readonly filePath?: string;
  readonly file?: string;
  readonly filename?: string;
  readonly content_snippet?: string;
  readonly contentSnippet?: string;
  readonly snippet?: string;
  readonly content?: string;
  readonly text?: string;
  readonly rank?: number | string;
  readonly symbol_id?: string;
  readonly symbolId?: string;
  readonly symbol?: string;
  readonly symbol_name?: string;
  readonly symbolName?: string;
  readonly name?: string;
  readonly line?: number | string;
  readonly line_start?: number | string;
  readonly lineStart?: number | string;
  readonly start_line?: number | string;
  readonly startLine?: number | string;
  readonly line_number?: number | string;
  readonly lineNumber?: number | string;
  readonly end_line?: number | string;
  readonly endLine?: number | string;
  readonly column?: number | string;
  readonly col?: number | string;
  readonly col_start?: number | string;
  readonly colStart?: number | string;
  readonly project_id?: string;
  readonly projectId?: string;
  readonly project?: string;
  readonly ref?: string;
  readonly query?: string;
  readonly [key: string]: unknown;
}

/** One normalized finding from any CI stage. */
export interface ActionableFinding {
  readonly tool?: string;
  readonly category?: string;
  readonly severity?: string;
  readonly rule?: string;
  readonly path?: string;
  readonly file_path?: string;
  readonly filePath?: string;
  readonly file?: string;
  readonly line?: number | string;
  readonly line_start?: number | string;
  readonly lineStart?: number | string;
  readonly start_line?: number | string;
  readonly col_start?: number | string;
  readonly colStart?: number | string;
  readonly column?: number | string;
  readonly message?: string;
  readonly summary?: string;
  readonly snippet?: string;
  readonly expected?: string | null;
  readonly actual?: string | null;
  readonly fix_hint?: string | null;
  readonly fixHint?: string | null;
  readonly autofixable?: boolean;
  readonly project_id?: string;
  readonly projectId?: string;
  readonly project?: string;
  readonly stage?: string;
  readonly status?: string;
  readonly [key: string]: unknown;
}

/** One stage of an I18 profile, in profile order. */
export interface CiStageResult {
  readonly name?: string;
  readonly stage?: string;
  readonly stage_name?: string;
  readonly stageName?: string;
  readonly tool?: string;
  readonly status?: string;
  readonly state?: string;
  readonly exit_code?: number | string | null;
  readonly exitCode?: number | string | null;
  readonly output?: string;
  readonly findings?: readonly ActionableFinding[];
  readonly diagnostics?: readonly ActionableFinding[];
  readonly issues?: readonly ActionableFinding[];
  readonly project_id?: string;
  readonly projectId?: string;
  readonly project?: string;
  readonly [key: string]: unknown;
}

/** The I18 report handed to W14. */
export interface CiProfileReport {
  readonly status?: string;
  readonly state?: string;
  readonly job_status?: string;
  readonly jobStatus?: string;
  readonly stages?: readonly CiStageResult[];
  readonly stageResults?: readonly CiStageResult[];
  readonly stage_results?: readonly CiStageResult[];
  readonly findings?: readonly ActionableFinding[];
  readonly diagnostics?: readonly (ActionableFinding | string)[];
  readonly issues?: readonly ActionableFinding[];
  readonly project_id?: string;
  readonly projectId?: string;
  readonly project?: string;
  readonly ref?: string;
  readonly query?: string;
  readonly generation?: number | string;
  readonly [key: string]: unknown;
}

/** The `{items, quality}` object a presenter commonly publishes. */
export interface IndexQueryResult {
  readonly items?: readonly CodeSearchHit[];
  readonly results?: readonly CodeSearchHit[];
  readonly hits?: readonly CodeSearchHit[];
  readonly matches?: readonly CodeSearchHit[];
  readonly quality?: CiProfileReport | null;
  readonly report?: CiProfileReport | null;
  readonly ci_profile?: CiProfileReport | null;
  readonly ciProfile?: CiProfileReport | null;
  readonly project_id?: string;
  readonly projectId?: string;
  readonly project?: string;
  readonly query?: string;
  readonly symbol?: string;
  readonly text?: string;
  readonly ref?: string;
  readonly request_id?: string;
  readonly requestId?: string;
  readonly generation?: number | string;
  readonly selection_generation?: number | string;
  readonly selectionGeneration?: number | string;
  readonly status?: string;
  readonly state?: string;
  readonly job_status?: string;
  readonly jobStatus?: string;
  readonly [key: string]: unknown;
}

export type IndexResultInput =
  | readonly CodeSearchHit[]
  | IndexQueryResult
  | null
  | undefined;

/** One search request. The query text, ref, and project scope the answer. */
export interface IndexQuery {
  readonly projectId?: string;
  readonly project_id?: string;
  readonly project?: string;
  readonly query?: string;
  readonly text?: string;
  readonly symbol?: string;
  readonly symbolName?: string;
  readonly symbol_name?: string;
  readonly ref?: string;
  readonly queryRef?: string;
  readonly query_ref?: string;
  readonly requestId?: string;
  readonly request_id?: string;
  readonly generation?: number;
  readonly selectionGeneration?: number;
  readonly selection_generation?: number;
  readonly [key: string]: unknown;
}

/** A token returned by `select`; pass it back with the matching response. */
export interface IndexQueryToken extends IndexQuery {
  readonly generation: number;
  readonly queryKey: string;
}

export type IndexRefusal =
  | "invalid-query"
  | "invalid-result"
  | "invalid-selection"
  | "stale-selection"
  | "stale-result"
  | "not-selected"
  | "foreign-project"
  | "query-mismatch"
  | "ref-mismatch";

/** One rendered match, normalized without losing its source fields. */
export interface IndexMatchView {
  readonly path: string;
  readonly line: number | null;
  readonly endLine: number | null;
  readonly column: number | null;
  readonly symbolId: string;
  readonly symbol: string;
  readonly rank: number | null;
  readonly snippet: string;
  readonly projectId: string | null;
  readonly ref: string | null;
  readonly raw: CodeSearchHit;
}

/** One rendered diagnostic, flattened from a report stage. */
export interface IndexDiagnosticView {
  readonly tool: string;
  readonly category: string;
  readonly severity: string;
  readonly rule: string;
  readonly path: string;
  readonly line: number | null;
  readonly column: number | null;
  readonly message: string;
  readonly snippet: string;
  readonly expected: string | null;
  readonly actual: string | null;
  readonly fixHint: string | null;
  readonly autofixable: boolean;
  readonly projectId: string | null;
  readonly stage: string;
  readonly status: string;
  readonly ref: string | null;
  readonly raw: ActionableFinding;
}

/** A scoped I24 navigation target: project, path, and inclusive line range. */
export interface IndexNavigation {
  readonly projectId: string | null;
  readonly path: string;
  readonly lineStart: number | null;
  readonly lineEnd: number | null;
  readonly column: number | null;
  readonly kind: "match" | "diagnostic";
  readonly severity: string;
  readonly symbolId: string;
  readonly ref: string | null;
  readonly generation: number;
  readonly href: string;
}

export interface NormalizedIndexStatus {
  readonly status: string;
  readonly label: string;
}

export interface IndexStageView extends NormalizedIndexStatus {
  readonly name: string;
  readonly exitCode: number | null;
  readonly output: string;
  readonly findings: readonly IndexDiagnosticView[];
}

/** The accepted card image. */
export interface IndexImage {
  readonly query: IndexQueryToken;
  readonly projectId: string | null;
  readonly matches: readonly IndexMatchView[];
  readonly diagnostics: readonly IndexDiagnosticView[];
  readonly report: CiProfileReport | null;
  readonly status: NormalizedIndexStatus;
  readonly jobStatus: string | null;
  readonly stages: readonly IndexStageView[];
  readonly empty: boolean;
  readonly generation: number;
  readonly navigation: readonly IndexNavigation[];
}

interface NormalizedQuery {
  readonly projectId: string | null;
  readonly text: string | null;
  readonly ref: string | null;
  readonly requestId: string | null;
  readonly generation: number | null;
  readonly queryKey: string;
}

interface NormalizedResult {
  readonly hits: readonly CodeSearchHit[];
  readonly report: CiProfileReport | null;
  readonly projectId: string | null;
  readonly queryText: string | null;
  readonly ref: string | null;
  readonly requestId: string | null;
  readonly generation: number | null;
  readonly jobStatus: string | null;
}

type RawRecord = Readonly<Record<string, unknown>>;

const PROJECT_FIELDS = ["projectId", "project_id", "project"] as const;
const TEXT_FIELDS = [
  "query",
  "text",
  "symbol",
  "symbolName",
  "symbol_name",
  "q",
] as const;
const REF_FIELDS = [
  "ref",
  "queryRef",
  "query_ref",
  "requestId",
  "request_id",
] as const;
const REQUEST_FIELDS = ["requestId", "request_id", "request"] as const;
const GENERATION_FIELDS = [
  "generation",
  "selectionGeneration",
  "selection_generation",
] as const;
const STATUS_FIELDS = [
  "status",
  "state",
  "jobStatus",
  "job_status",
  "overallStatus",
  "overall_status",
] as const;
const PATH_FIELDS = [
  "path",
  "file_path",
  "filePath",
  "file",
  "filename",
] as const;
const LINE_FIELDS = [
  "line",
  "line_start",
  "lineStart",
  "start_line",
  "startLine",
  "line_number",
  "lineNumber",
] as const;
const END_LINE_FIELDS = ["end_line", "endLine", "line_end", "lineEnd"] as const;
const COLUMN_FIELDS = [
  "col_start",
  "colStart",
  "column",
  "col",
] as const;
const SYMBOL_ID_FIELDS = ["symbol_id", "symbolId", "symbol"] as const;
const SYMBOL_NAME_FIELDS = [
  "symbol_name",
  "symbolName",
  "name",
  "title",
] as const;
const SNIPPET_FIELDS = [
  "content_snippet",
  "contentSnippet",
  "snippet",
  "content",
  "text",
] as const;
const RANK_FIELDS = ["rank", "score"] as const;
const SEVERITY_FIELDS = ["severity", "level", "kind"] as const;
const MESSAGE_FIELDS = ["message", "summary", "detail", "text"] as const;
const RULE_FIELDS = ["rule", "code", "rule_id", "ruleId"] as const;
const TOOL_FIELDS = ["tool", "check", "analyzer", "source"] as const;
const CATEGORY_FIELDS = ["category", "kind", "class"] as const;
const STAGE_NAME_FIELDS = [
  "name",
  "stage",
  "stage_name",
  "stageName",
  "tool",
] as const;
const EXIT_CODE_FIELDS = ["exit_code", "exitCode", "code"] as const;
const FINDING_COLLECTION_FIELDS = [
  "findings",
  "diagnostics",
  "issues",
  "problems",
] as const;
const HIT_COLLECTION_FIELDS = [
  "items",
  "results",
  "hits",
  "matches",
  "rows",
] as const;
const REPORT_FIELDS = [
  "quality",
  "report",
  "ciProfile",
  "ci_profile",
  "profileReport",
  "profile_report",
] as const;
const STAGE_COLLECTION_FIELDS = [
  "stages",
  "stageResults",
  "stage_results",
  "results",
] as const;

const SEVERITY_ORDER = ["error", "warning", "info"] as const;

/**
 * Render one search response and its profile report.
 *
 * This is the W14 contract entry point. The direct form is used when the
 * caller already holds a confirmed, current response; `IndexView.showResult`
 * is the gated form for an outstanding request.
 */
export function renderQuality(
  results: IndexResultInput,
  report?: CiProfileReport | HTMLElement | null,
  root?: HTMLElement | null,
): void {
  renderDirect(results, report, root);
}

/**
 * Render the card snippet form.
 *
 * `renderIndexMatches(queryResult.items, queryResult.quality)` is accepted,
 * as is the whole `{items, quality}` object and an explicit root.
 */
export function renderIndexMatches(
  results: IndexResultInput,
  report?: CiProfileReport | HTMLElement | null,
  root?: HTMLElement | null,
): void {
  renderDirect(results, report, root);
}

/** Alias for callers that name the whole response object. */
export function renderIndexResult(
  result: IndexResultInput,
  report?: CiProfileReport | HTMLElement | null,
  root?: HTMLElement | null,
): void {
  renderDirect(result, report, root);
}

/** Start one scoped index request on a shared panel. */
export function selectIndexQuery(
  query: IndexQuery | string,
  root?: HTMLElement | null,
): IndexQueryToken {
  return sharedView(root).select(query);
}

/** Start one scoped index request for a project on a shared panel. */
export function selectIndexProject(
  projectId: string,
  query?: string | null,
  root?: HTMLElement | null,
): IndexQueryToken {
  return sharedView(root).selectProject(projectId, query);
}

/** Apply one response on a shared panel, refusing stale/foreign answers. */
export function showIndexResult(
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showIndexResult(
  selection: IndexQuery | IndexQueryToken | string,
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showIndexResult(
  selectionOrResults:
    | IndexQuery
    | IndexQueryToken
    | string
    | IndexResultInput,
  resultsOrReport?: IndexResultInput | CiProfileReport | null,
  reportOrRoot?: CiProfileReport | HTMLElement | null,
  maybeRoot?: HTMLElement | null,
): boolean {
  return showOnShared(
    selectionOrResults,
    resultsOrReport,
    reportOrRoot,
    maybeRoot,
  );
}

/** Alias for the same gated operation. */
export function showIndexMatches(
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showIndexMatches(
  selection: IndexQuery | IndexQueryToken | string,
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showIndexMatches(
  selectionOrResults:
    | IndexQuery
    | IndexQueryToken
    | string
    | IndexResultInput,
  resultsOrReport?: IndexResultInput | CiProfileReport | null,
  reportOrRoot?: CiProfileReport | HTMLElement | null,
  maybeRoot?: HTMLElement | null,
): boolean {
  return showOnShared(
    selectionOrResults,
    resultsOrReport,
    reportOrRoot,
    maybeRoot,
  );
}

/** Alias for the same gated operation. */
export function showQuality(
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showQuality(
  selection: IndexQuery | IndexQueryToken | string,
  results: IndexResultInput,
  report?: CiProfileReport | null,
  root?: HTMLElement | null,
): boolean;
export function showQuality(
  selectionOrResults:
    | IndexQuery
    | IndexQueryToken
    | string
    | IndexResultInput,
  resultsOrReport?: IndexResultInput | CiProfileReport | null,
  reportOrRoot?: CiProfileReport | HTMLElement | null,
  maybeRoot?: HTMLElement | null,
): boolean {
  return showOnShared(
    selectionOrResults,
    resultsOrReport,
    reportOrRoot,
    maybeRoot,
  );
}

function showOnShared(
  selectionOrResults:
    | IndexQuery
    | IndexQueryToken
    | string
    | IndexResultInput,
  resultsOrReport?: IndexResultInput | CiProfileReport | null,
  reportOrRoot?: CiProfileReport | HTMLElement | null,
  maybeRoot?: HTMLElement | null,
): boolean {
  if (isResultInput(selectionOrResults)) {
    const results = selectionOrResults as IndexResultInput;
    const report = isBareReport(resultsOrReport)
      ? (resultsOrReport as CiProfileReport)
      : null;
    const root = isRootLike(reportOrRoot) ? reportOrRoot : maybeRoot;
    const view = sharedView(root);
    const current = view.selectedQuery;
    return current === null
      ? view.showResult(results, report)
      : view.showResult(current, results, report);
  }

  let root = maybeRoot ?? null;
  let report: CiProfileReport | null = null;
  let results = resultsOrReport as IndexResultInput;
  if (isRootLike(reportOrRoot)) {
    root = reportOrRoot;
  } else if (reportOrRoot !== null && reportOrRoot !== undefined) {
    report = reportOrRoot as CiProfileReport;
  }
  if (isBareReport(resultsOrReport)) {
    report = resultsOrReport as CiProfileReport;
    results = [];
  }
  return sharedView(root).showResult(
    selectionOrResults as IndexQuery | IndexQueryToken | string,
    results,
    report,
  );
}

/** Build one scoped navigation target from a match or diagnostic. */
export function scopedNavigation(
  target: IndexMatchView | IndexDiagnosticView,
  projectId?: string | null,
  generation = 0,
): IndexNavigation {
  return navigationOf(
    target,
    projectId ?? target.projectId,
    generation,
  );
}

/**
 * Interactive index panel bound to its root element.
 *
 * `select` is the request token, `showResult` applies exactly one matching
 * answer, and `renderIndexMatches`/`renderQuality` are the direct renderers
 * for a response that is already known to be current.
 */
export class IndexView {
  private readonly root: HTMLElement;

  private selectedValue: NormalizedQuery | null = null;

  private appliedValue: IndexImage | null = null;

  private generationValue = 0;

  private refusalValue: IndexRefusal | null = null;

  private lastNavigationValue: IndexNavigation | null = null;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
  }

  /** The latest requested scope and its generation, or null. */
  get selectedQuery(): IndexQueryToken | null {
    return this.selectedValue === null ? null : tokenOf(this.selectedValue);
  }

  get currentQuery(): IndexQueryToken | null {
    return this.selectedQuery;
  }

  get selectedProjectId(): string | null {
    return this.selectedValue?.projectId ?? null;
  }

  get projectId(): string | null {
    return this.appliedValue?.projectId ?? this.selectedProjectId;
  }

  get selectionGeneration(): number {
    return this.selectedValue?.generation ?? this.generationValue;
  }

  /** The accepted image, including an explicit empty match list. */
  get snapshot(): IndexImage | null {
    return this.appliedValue;
  }

  get applied(): IndexImage | null {
    return this.appliedValue;
  }

  get image(): IndexImage | null {
    return this.appliedValue;
  }

  get matches(): readonly IndexMatchView[] {
    return this.appliedValue?.matches ?? [];
  }

  get results(): readonly IndexMatchView[] {
    return this.matches;
  }

  get hits(): readonly IndexMatchView[] {
    return this.matches;
  }

  get diagnostics(): readonly IndexDiagnosticView[] {
    return this.appliedValue?.diagnostics ?? [];
  }

  get errors(): readonly IndexDiagnosticView[] {
    return this.diagnostics;
  }

  get findings(): readonly IndexDiagnosticView[] {
    return this.diagnostics;
  }

  get matchCount(): number {
    return this.matches.length;
  }

  get diagnosticCount(): number {
    return this.diagnostics.length;
  }

  get quality(): CiProfileReport | null {
    return this.report;
  }

  get qualityStatus(): string | null {
    return this.status;
  }

  get isEmpty(): boolean {
    return this.empty;
  }

  get report(): CiProfileReport | null {
    return this.appliedValue?.report ?? null;
  }

  get status(): string | null {
    return this.appliedValue?.status.status ?? null;
  }

  get jobStatus(): string | null {
    return this.appliedValue?.jobStatus ?? null;
  }

  get stages(): readonly IndexStageView[] {
    return this.appliedValue?.stages ?? [];
  }

  get navigation(): readonly IndexNavigation[] {
    return this.appliedValue?.navigation ?? [];
  }

  get lastNavigation(): IndexNavigation | null {
    return this.lastNavigationValue;
  }

  get empty(): boolean {
    return this.appliedValue === null || this.appliedValue.empty;
  }

  get lastRefusal(): IndexRefusal | null {
    return this.refusalValue;
  }

  get refusal(): IndexRefusal | null {
    return this.refusalValue;
  }

  /**
   * Start one request.
   *
   * A string is the project id, optionally followed by the query text through
   * `selectProject`. The generation is monotonic even when the caller supplies
   * an older value.
   */
  select(query: IndexQuery | string, queryText?: string | null): IndexQueryToken {
    const normalized = normalizeQuery(
      typeof query === "string" && queryText !== undefined && queryText !== null
        ? { projectId: query, query: queryText }
        : query,
    );
    if (normalized === null) {
      this.refusalValue = "invalid-query";
      throw new TypeError("Index query must name a project or query");
    }
    const requested = normalized.generation ?? 0;
    this.generationValue = Math.max(this.generationValue + 1, requested);
    const selected: NormalizedQuery = {
      ...normalized,
      generation: this.generationValue,
    };
    this.selectedValue = selected;
    this.refusalValue = null;
    return tokenOf(selected);
  }

  beginQuery(query: IndexQuery | string): IndexQueryToken {
    return this.select(query);
  }

  requestQuery(query: IndexQuery | string): IndexQueryToken {
    return this.select(query);
  }

  query(query: IndexQuery | string): IndexQueryToken {
    return this.select(query);
  }

  selectQuery(query: IndexQuery | string): IndexQueryToken {
    return this.select(query);
  }

  request(query: IndexQuery | string): IndexQueryToken {
    return this.select(query);
  }

  selectProject(projectId: string, queryText?: string | null): IndexQueryToken {
    const next: Record<string, unknown> = { projectId };
    if (queryText !== undefined && queryText !== null) {
      next["query"] = queryText;
    }
    return this.select(next);
  }

  switchProject(projectId: string, queryText?: string | null): IndexQueryToken {
    return this.selectProject(projectId, queryText);
  }

  /**
   * Apply one response if its token still owns the panel.
   *
   * A malformed selection, an older generation, another query/ref at the
   * current generation, a foreign project, or a stale result generation is
   * refused before the DOM is touched. The previous image stays intact.
   *
   * The direct form `showResult(results, report)` uses the current token when
   * one exists; without a token it renders the accepted response directly.
   */
  showResult(results: IndexResultInput, report?: CiProfileReport | null): boolean;
  showResult(
    selection: IndexQuery | IndexQueryToken | string,
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): boolean;
  showResult(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  private dispatch(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    if (isResultInput(selectionOrResults)) {
      const directResults = selectionOrResults as IndexResultInput;
      const directReport = isBareReport(resultsOrReport)
        ? (resultsOrReport as CiProfileReport)
        : (maybeReport ?? null);
      const current = this.selectedValue;
      if (current === null) {
        this.renderResult(directResults, directReport);
        return this.appliedValue !== null && this.refusalValue === null;
      }
      return this.applyShow(tokenOf(current), directResults, directReport);
    }

    const bareReport = isBareReport(resultsOrReport);
    return this.applyShow(
      selectionOrResults as IndexQuery | IndexQueryToken | string,
      bareReport ? [] : (resultsOrReport as IndexResultInput),
      bareReport
        ? (resultsOrReport as CiProfileReport)
        : (maybeReport ?? null),
    );
  }

  private applyShow(
    selection: IndexQuery | IndexQueryToken | string,
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): boolean {
    const requested = normalizeQuery(selection);
    if (requested === null) {
      this.refusalValue = "invalid-selection";
      return false;
    }

    const current = this.selectedValue;
    let generation = requested.generation;
    if (generation !== null && !safeGeneration(generation)) {
      this.refusalValue = "invalid-selection";
      return false;
    }

    if (current !== null) {
      const currentGeneration = current.generation ?? 0;
      if (generation !== null && generation < currentGeneration) {
        this.refusalValue = "stale-selection";
        return false;
      }
      if (generation === null) {
        if (!sameScope(requested, current)) {
          this.refusalValue =
            requested.projectId !== null &&
            requested.projectId !== current.projectId
              ? "stale-selection"
              : "not-selected";
          return false;
        }
        generation = currentGeneration;
      } else if (
        generation === currentGeneration &&
        requested.queryKey !== current.queryKey
      ) {
        this.refusalValue = "not-selected";
        return false;
      }
    } else {
      generation = generation ?? this.generationValue;
    }

    if (generation === null || !safeGeneration(generation)) {
      this.refusalValue = "invalid-selection";
      return false;
    }

    const result = normalizeResult(results, report);
    if (result === null) {
      this.refusalValue = "invalid-result";
      return false;
    }

    const latest = Math.max(this.generationValue, current?.generation ?? 0);
    if (result.generation !== null) {
      if (!safeGeneration(result.generation)) {
        this.refusalValue = "invalid-result";
        return false;
      }
      if (result.generation < latest) {
        this.refusalValue = "stale-result";
        return false;
      }
      if (result.generation > generation) {
        generation = result.generation;
      }
    }
    if (generation < latest) {
      this.refusalValue = "stale-selection";
      return false;
    }

    const scoped = scopeResult(requested, result);
    if (!scoped.accepted) {
      this.refusalValue = scoped.refusal;
      return false;
    }

    this.generationValue = Math.max(this.generationValue, generation);
    const selected: NormalizedQuery = { ...requested, generation };
    this.selectedValue = selected;
    const image = imageOf(selected, scoped.result);
    this.appliedValue = image;
    this.refusalValue = null;
    renderIndexImage(this.root, image);
    return true;
  }

  applyResult(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  show(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  apply(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  showMatches(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  showQuality(
    selectionOrResults:
      | IndexQuery
      | IndexQueryToken
      | string
      | IndexResultInput,
    resultsOrReport?: IndexResultInput | CiProfileReport | null,
    maybeReport?: CiProfileReport | null,
  ): boolean {
    return this.dispatch(selectionOrResults, resultsOrReport, maybeReport);
  }

  /**
   * Direct render for a response that is already known to be current.
   *
   * The scope comes from the response metadata when present, otherwise from
   * the selected query. A new direct image starts the next generation so a
   * later late response for the old token cannot overwrite it.
   */
  renderResult(
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): void {
    const result = normalizeResult(results, report);
    if (result === null) {
      this.refusalValue = "invalid-result";
      return;
    }
    const current = this.selectedValue;
    const projectId =
      result.projectId ?? current?.projectId ?? inferProjectId(result);
    const text = result.queryText ?? current?.text ?? null;
    const ref = result.ref ?? current?.ref ?? null;
    const requestId = result.requestId ?? current?.requestId ?? null;
    const generation = this.generationValue + 1;
    const base: Omit<NormalizedQuery, "queryKey"> = {
      projectId,
      text,
      ref,
      requestId,
      generation,
    };
    const selected: NormalizedQuery = {
      ...base,
      queryKey: buildQueryKey(base),
    };
    const normalized: NormalizedResult = {
      ...result,
      projectId,
      queryText: text,
      ref,
      requestId,
    };
    const scoped = scopeResult(selected, normalized);
    if (!scoped.accepted) {
      this.refusalValue = scoped.refusal;
      return;
    }
    this.generationValue = generation;
    this.selectedValue = selected;
    const image = imageOf(selected, scoped.result);
    this.appliedValue = image;
    this.refusalValue = null;
    renderIndexImage(this.root, image);
  }

  renderIndexMatches(
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): void {
    this.renderResult(results, report);
  }

  renderQuality(
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): void {
    this.renderResult(results, report);
  }

  render(
    results: IndexResultInput,
    report?: CiProfileReport | null,
  ): void {
    this.renderResult(results, report);
  }

  /**
   * Resolve one rendered match or diagnostic to a scoped I24 target.
   *
   * A path outside the selected project (absolute, `..`, or backslash) has no
   * scoped navigation and returns null. A not-yet-rendered path still receives
   * a target only when it stays relative to the selected project.
   */
  navigate(
    path: string,
    line?: number | null,
    kind: "match" | "diagnostic" = "match",
  ): IndexNavigation | null {
    if (!isScopedPath(path)) {
      return null;
    }
    const wanted = positiveInteger(line) ?? null;
    const matches = this.navigation.filter(
      (target) =>
        target.kind === kind &&
        target.path === path &&
        (wanted === null || target.lineStart === wanted),
    );
    const found = matches[0] ?? null;
    if (found !== null) {
      this.lastNavigationValue = found;
      return found;
    }
    if (this.appliedValue === null && this.selectedValue === null) {
      return null;
    }
    const generation =
      this.appliedValue?.generation ?? this.selectedValue?.generation ?? 0;
    const navigation: IndexNavigation = {
      projectId: this.projectId,
      path,
      lineStart: wanted,
      lineEnd: wanted,
      column: null,
      kind,
      severity: "",
      symbolId: "",
      ref: this.selectedValue?.ref ?? null,
      generation,
      href: hrefFor(path, wanted, wanted),
    };
    this.lastNavigationValue = navigation;
    return navigation;
  }

  openMatch(path: string, line?: number | null): IndexNavigation | null {
    return this.navigate(path, line, "match");
  }

  openDiagnostic(path: string, line?: number | null): IndexNavigation | null {
    return this.navigate(path, line, "diagnostic");
  }

  /** Remove the image and reset the request generation. */
  clear(): void {
    this.selectedValue = null;
    this.appliedValue = null;
    this.generationValue = 0;
    this.refusalValue = null;
    this.lastNavigationValue = null;
    this.root.replaceChildren();
  }
}

const sharedViews = new WeakMap<HTMLElement, IndexView>();

function sharedView(root?: HTMLElement | null): IndexView {
  const target = requireRoot(root ?? defaultIndexRoot());
  let view = sharedViews.get(target);
  if (view === undefined) {
    view = new IndexView(target);
    sharedViews.set(target, view);
  }
  return view;
}

function renderDirect(
  results: IndexResultInput,
  report?: CiProfileReport | HTMLElement | null,
  root?: HTMLElement | null,
): void {
  if (isRootLike(report)) {
    sharedView(report).renderResult(results, null);
    return;
  }
  if (isRootLike(root)) {
    sharedView(root).renderResult(results, report as CiProfileReport | null);
    return;
  }
  sharedView(root).renderResult(results, report as CiProfileReport | null);
}

function normalizeQuery(value: unknown): NormalizedQuery | null {
  if (typeof value === "string") {
    const projectId = value.trim().length > 0 ? value : null;
    if (projectId === null) {
      return null;
    }
    const base: Omit<NormalizedQuery, "queryKey"> = {
      projectId,
      text: null,
      ref: null,
      requestId: null,
      generation: null,
    };
    return { ...base, queryKey: buildQueryKey(base) };
  }

  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const generation = firstInteger(record, GENERATION_FIELDS);
  if (generation !== null && !safeGeneration(generation)) {
    return null;
  }
  const base: Omit<NormalizedQuery, "queryKey"> = {
    projectId: firstText(record, PROJECT_FIELDS),
    text: firstText(record, TEXT_FIELDS),
    ref: firstText(record, REF_FIELDS),
    requestId: firstText(record, REQUEST_FIELDS),
    generation,
  };
  return { ...base, queryKey: buildQueryKey(base) };
}

function buildQueryKey(query: Omit<NormalizedQuery, "queryKey">): string {
  return JSON.stringify([
    query.projectId,
    query.text,
    query.ref,
    query.requestId,
  ]);
}

function tokenOf(query: NormalizedQuery): IndexQueryToken {
  return {
    ...(query.projectId === null ? {} : { projectId: query.projectId }),
    ...(query.text === null ? {} : { query: query.text }),
    ...(query.ref === null ? {} : { ref: query.ref }),
    ...(query.requestId === null ? {} : { requestId: query.requestId }),
    generation: query.generation ?? 0,
    queryKey: query.queryKey,
  };
}

function sameScope(first: NormalizedQuery, second: NormalizedQuery): boolean {
  return first.queryKey === second.queryKey;
}

function normalizeResult(
  input: IndexResultInput,
  reportInput?: CiProfileReport | null,
): NormalizedResult | null {
  const record = asRecord(input);
  let hits: readonly CodeSearchHit[] = [];
  let report: CiProfileReport | null = asRecord(reportInput) as CiProfileReport | null;
  let projectId: string | null = null;
  let queryText: string | null = null;
  let ref: string | null = null;
  let requestId: string | null = null;
  let generation: number | null = null;
  let jobStatus: string | null = null;

  if (Array.isArray(input)) {
    hits = input as readonly CodeSearchHit[];
  } else if (record !== null) {
    const directHits = hitArray(record);
    hits = directHits ?? [];
    const embedded = reportRecord(record);
    if (report === null) {
      report = embedded;
    }
    if (report === null && directHits === null && looksLikeReport(record)) {
      report = record as CiProfileReport;
    }
    projectId = firstText(record, PROJECT_FIELDS);
    queryText = firstText(record, TEXT_FIELDS);
    ref = firstText(record, ["ref", "queryRef", "query_ref"] as const);
    requestId = firstText(record, REQUEST_FIELDS);
    generation = firstInteger(record, GENERATION_FIELDS);
    jobStatus = firstText(record, ["jobStatus", "job_status", "status", "state"] as const);
  } else if (input !== null && input !== undefined) {
    return null;
  }

  if (report !== null) {
    projectId = projectId ?? firstText(report, PROJECT_FIELDS);
    queryText = queryText ?? firstText(report, ["query"] as const);
    ref = ref ?? firstText(report, ["ref"] as const);
  }

  if (generation !== null && !safeGeneration(generation)) {
    return null;
  }

  const normalizedHits: CodeSearchHit[] = [];
  for (const rawHit of hits) {
    const hit = asRecord(rawHit);
    if (hit !== null) {
      normalizedHits.push(hit as CodeSearchHit);
    }
  }
  return {
    hits: normalizedHits,
    report,
    projectId,
    queryText,
    ref,
    requestId,
    generation,
    jobStatus,
  };
}

function hitArray(record: RawRecord): readonly CodeSearchHit[] | null {
  for (const name of HIT_COLLECTION_FIELDS) {
    const value = record[name];
    if (Array.isArray(value)) {
      return value as readonly CodeSearchHit[];
    }
  }
  return null;
}

function looksLikeReport(record: RawRecord): boolean {
  if (
    STAGE_COLLECTION_FIELDS.some((name) => Array.isArray(record[name])) ||
    FINDING_COLLECTION_FIELDS.some((name) => Array.isArray(record[name]))
  ) {
    return true;
  }
  return STATUS_FIELDS.some((name) => record[name] !== undefined);
}

function isResultInput(value: unknown): value is IndexResultInput {
  if (Array.isArray(value)) {
    return true;
  }
  if (value === null || value === undefined) {
    return true;
  }
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  if (hitArray(record) !== null || reportRecord(record) !== null) {
    return true;
  }
  return looksLikeReport(record);
}

function isBareReport(value: unknown): boolean {
  const record = asRecord(value);
  return (
    record !== null &&
    hitArray(record) === null &&
    reportRecord(record) === null &&
    looksLikeReport(record)
  );
}

function reportRecord(record: RawRecord): CiProfileReport | null {
  for (const name of REPORT_FIELDS) {
    const value = record[name];
    const nested = asRecord(value);
    if (nested !== null) {
      return nested as CiProfileReport;
    }
  }
  return null;
}

function inferProjectId(result: NormalizedResult): string | null {
  let found: string | null = null;
  for (const rawHit of result.hits) {
    const projectId = firstText(asRecord(rawHit), PROJECT_FIELDS);
    if (projectId === null) {
      continue;
    }
    if (found === null) {
      found = projectId;
    } else if (found !== projectId) {
      return null;
    }
  }
  if (result.report !== null) {
    for (const stage of stageRecords(result.report)) {
      const findings = findingsOf(stage);
      for (const finding of findings) {
        const projectId = firstText(asRecord(finding), PROJECT_FIELDS);
        if (projectId === null) {
          continue;
        }
        if (found === null) {
          found = projectId;
        } else if (found !== projectId) {
          return null;
        }
      }
    }
  }
  return found;
}

interface ScopedResult {
  readonly accepted: true;
  readonly result: NormalizedResult;
}

interface RejectedResult {
  readonly accepted: false;
  readonly refusal: IndexRefusal;
}

function scopeResult(
  query: NormalizedQuery,
  result: NormalizedResult,
): ScopedResult | RejectedResult {
  const selectedProject = query.projectId;
  const responseProject = result.projectId;

  if (
    selectedProject !== null &&
    responseProject !== null &&
    selectedProject !== responseProject
  ) {
    return { accepted: false, refusal: "foreign-project" };
  }

  if (
    query.text !== null &&
    result.queryText !== null &&
    query.text !== result.queryText
  ) {
    return { accepted: false, refusal: "query-mismatch" };
  }
  if (
    query.ref !== null &&
    result.ref !== null &&
    query.ref !== result.ref
  ) {
    return { accepted: false, refusal: "ref-mismatch" };
  }

  let hits = result.hits;
  if (selectedProject !== null) {
    const kept = hits.filter((hit) => {
      const owner = firstText(asRecord(hit), PROJECT_FIELDS);
      return owner === null || owner === selectedProject;
    });
    if (hits.length > 0 && kept.length === 0) {
      return { accepted: false, refusal: "foreign-project" };
    }
    hits = kept;
  }

  const report = result.report;
  let findings = report === null ? [] : allFindings(report);
  if (selectedProject !== null) {
    const originalFindings = findings;
    const kept = findings.filter((finding) => {
      const owner = firstText(asRecord(finding), PROJECT_FIELDS);
      return owner === null || owner === selectedProject;
    });
    if (
      originalFindings.length > 0 &&
      kept.length === 0 &&
      hits.length === 0
    ) {
      return { accepted: false, refusal: "foreign-project" };
    }
    findings = kept;
  }

  return {
    accepted: true,
    result: {
      ...result,
      hits,
      report: report === null ? null : withFindings(report, findings),
    },
  };
}

function withFindings(
  report: CiProfileReport,
  findings: readonly ActionableFinding[],
): CiProfileReport {
  return {
    ...report,
    findings,
    stages: stageRecords(report).map((stage) => ({
      ...stage,
      findings: findingsOf(stage).filter((finding) => findings.includes(finding)),
    })),
  };
}

function stageRecords(report: CiProfileReport): readonly CiStageResult[] {
  const record = asRecord(report);
  if (record === null) {
    return [];
  }
  for (const name of STAGE_COLLECTION_FIELDS) {
    const value = record[name];
    if (Array.isArray(value)) {
      return value
        .map((stage) => asRecord(stage))
        .filter((stage): stage is CiStageResult => stage !== null);
    }
  }
  return [];
}

function allFindings(report: CiProfileReport): readonly ActionableFinding[] {
  const record = asRecord(report);
  const collected: ActionableFinding[] = [];
  if (record !== null) {
    for (const name of FINDING_COLLECTION_FIELDS) {
      const value = record[name];
      if (!Array.isArray(value)) {
        continue;
      }
      for (const entry of value) {
        const finding = asRecord(entry);
        if (finding !== null) {
          collected.push(finding as ActionableFinding);
        }
      }
    }
  }
  for (const stage of stageRecords(report)) {
    collected.push(...findingsOf(stage));
  }
  return dedupeFindings(collected);
}

function dedupeFindings(
  findings: readonly ActionableFinding[],
): readonly ActionableFinding[] {
  const seen = new Set<string>();
  const result: ActionableFinding[] = [];
  for (const finding of findings) {
    const key = JSON.stringify([
      firstText(asRecord(finding), PATH_FIELDS),
      firstInteger(asRecord(finding), LINE_FIELDS),
      firstText(asRecord(finding), MESSAGE_FIELDS),
      firstText(asRecord(finding), RULE_FIELDS),
    ]);
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    result.push(finding);
  }
  return result;
}

function findingsOf(stage: CiStageResult): readonly ActionableFinding[] {
  const record = asRecord(stage);
  if (record === null) {
    return [];
  }
  for (const name of FINDING_COLLECTION_FIELDS) {
    const value = record[name];
    if (Array.isArray(value)) {
      return value
        .map((finding) => asRecord(finding))
        .filter(
          (finding): finding is ActionableFinding => finding !== null,
        );
    }
  }
  return [];
}

function imageOf(
  query: NormalizedQuery,
  result: NormalizedResult,
): IndexImage {
  const matches = result.hits.map((hit) => normalizeHit(hit));
  const report = result.report;
  const stages = report === null ? [] : normalizeStages(report);
  const diagnostics =
    report === null
      ? []
      : allFindings(report).map((finding) =>
          normalizeDiagnostic(finding, stageFor(report, finding)),
        );
  const status = normalizeStatus(
    result.jobStatus ??
      (report === null ? null : firstText(asRecord(report), STATUS_FIELDS)) ??
      reportStatus(stages),
  );
  const projectId =
    query.projectId ?? result.projectId ?? inferProjectId(result);
  const navigation: IndexNavigation[] = [
    ...matches.map((match) =>
      navigationOf(match, match.projectId ?? projectId, query.generation ?? 0),
    ),
    ...diagnostics.map((diagnostic) =>
      navigationOf(
        diagnostic,
        diagnostic.projectId ?? projectId,
        query.generation ?? 0,
      ),
    ),
  ];
  return {
    query: tokenOf(query),
    projectId,
    matches,
    diagnostics,
    report,
    status,
    jobStatus: result.jobStatus,
    stages,
    empty: matches.length === 0,
    generation: query.generation ?? 0,
    navigation,
  };
}

function normalizeHit(hit: CodeSearchHit): IndexMatchView {
  const record = asRecord(hit);
  const line = firstInteger(record, LINE_FIELDS);
  const endLine = firstInteger(record, END_LINE_FIELDS);
  const projectId = firstText(record, PROJECT_FIELDS);
  return {
    path: firstText(record, PATH_FIELDS) ?? "",
    line,
    endLine: endLine ?? line,
    column: firstInteger(record, COLUMN_FIELDS),
    symbolId: firstText(record, SYMBOL_ID_FIELDS) ?? "",
    symbol: firstText(record, SYMBOL_NAME_FIELDS) ?? "",
    rank: firstNumber(record, RANK_FIELDS),
    snippet: firstText(record, SNIPPET_FIELDS) ?? "",
    projectId,
    ref: firstText(record, ["ref"] as const),
    raw: hit,
  };
}

function normalizeStages(report: CiProfileReport): readonly IndexStageView[] {
  return stageRecords(report).map((stage) => {
    const record = asRecord(stage);
    const findings = findingsOf(stage).map((finding) =>
      normalizeDiagnostic(finding, stageName(stage)),
    );
    const status = normalizeStatus(
      firstText(record, STATUS_FIELDS) ?? "unknown",
    );
    return {
      name: stageName(stage),
      status: status.status,
      label: status.label,
      exitCode: firstInteger(record, EXIT_CODE_FIELDS),
      output: firstText(record, ["output"] as const) ?? "",
      findings,
    };
  });
}

function stageName(stage: CiStageResult): string {
  return firstText(asRecord(stage), STAGE_NAME_FIELDS) ?? "stage";
}

function stageFor(
  report: CiProfileReport,
  finding: ActionableFinding,
): string {
  for (const stage of stageRecords(report)) {
    if (findingsOf(stage).includes(finding)) {
      return stageName(stage);
    }
  }
  return firstText(asRecord(finding), ["stage"] as const) ?? "";
}

function normalizeDiagnostic(
  finding: ActionableFinding,
  stage: string,
): IndexDiagnosticView {
  const record = asRecord(finding);
  const path = firstText(record, PATH_FIELDS) ?? "";
  const line = firstInteger(record, LINE_FIELDS);
  return {
    tool: firstText(record, TOOL_FIELDS) ?? "",
    category: firstText(record, CATEGORY_FIELDS) ?? "",
    severity:
      firstText(record, SEVERITY_FIELDS) ??
      (record !== null && record["severity"] === undefined ? "error" : ""),
    rule: firstText(record, RULE_FIELDS) ?? "",
    path,
    line,
    column: firstInteger(record, COLUMN_FIELDS),
    message: firstText(record, MESSAGE_FIELDS) ?? "",
    snippet: firstText(record, SNIPPET_FIELDS) ?? "",
    expected: firstText(record, ["expected"] as const),
    actual: firstText(record, ["actual"] as const),
    fixHint: firstText(
      record,
      ["fix_hint", "fixHint", "fix"] as const,
    ),
    autofixable:
      record !== null &&
      (record["autofixable"] === true || record["autofixable"] === "true"),
    projectId: firstText(record, PROJECT_FIELDS),
    stage:
      stage.length > 0
        ? stage
        : firstText(record, ["stage", "stage_name", "stageName"] as const) ?? "",
    status: firstText(record, STATUS_FIELDS) ?? "",
    ref: firstText(record, ["ref"] as const),
    raw: finding,
  };
}

function normalizeStatus(raw: string | null): NormalizedIndexStatus {
  const word = raw === null ? "" : token(raw);
  if (word === "timed_out" || word === "timedout") {
    return { status: "timeout", label: "timeout" };
  }
  if (word.length === 0) {
    return { status: "unknown", label: "unknown" };
  }
  return { status: word, label: word };
}

function reportStatus(stages: readonly IndexStageView[]): string {
  if (stages.some((stage) => stage.status === "timeout")) {
    return "timeout";
  }
  if (stages.some((stage) => stage.status === "failed")) {
    return "failed";
  }
  if (stages.length > 0) {
    return "passed";
  }
  return "unknown";
}

function navigationOf(
  target: IndexMatchView | IndexDiagnosticView,
  projectId: string | null,
  generation: number,
): IndexNavigation {
  const isMatch = "symbolId" in target;
  const lineStart = target.line;
  const lineEnd = isMatch ? target.endLine : target.line;
  return {
    projectId,
    path: target.path,
    lineStart,
    lineEnd,
    column: target.column,
    kind: isMatch ? "match" : "diagnostic",
    severity: isMatch ? "" : target.severity,
    symbolId: isMatch ? target.symbolId : "",
    ref: target.ref,
    generation,
    href: hrefFor(target.path, lineStart, lineEnd),
  };
}

function renderIndexImage(root: HTMLElement, image: IndexImage): void {
  const target = requireRoot(root);
  const owner = target.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Index root must belong to a document");
  }

  const key = `${image.projectId ?? ""}:${image.query.queryKey}:${String(image.generation)}`;
  setData(target, "view", "index");
  if (image.projectId !== null) {
    setData(target, "projectId", image.projectId);
  }
  if (image.query.query !== undefined) {
    setData(target, "query", image.query.query);
  }
  if (image.query.ref !== undefined) {
    setData(target, "ref", image.query.ref);
  }
  setData(target, "generation", String(image.generation));
  setData(target, "queryKey", image.query.queryKey);
  setData(target, "key", key);
  setData(target, "status", image.status.status);
  setData(target, "jobStatus", image.jobStatus ?? "");
  setData(target, "empty", image.empty ? "true" : "false");
  setData(target, "state", image.empty ? "empty" : "ready");
  setData(target, "matches", String(image.matches.length));
  setData(target, "diagnostics", String(image.diagnostics.length));

  const section = element(owner, "section", "index-view index-panel");
  section.tabIndex = 0;
  setData(section, "projectId", image.projectId ?? "");
  setData(section, "query", image.query.query ?? "");
  setData(section, "generation", String(image.generation));
  setData(section, "queryKey", image.query.queryKey);
  setData(section, "key", key);
  setData(section, "status", image.status.status);
  setData(section, "empty", image.empty ? "true" : "false");
  setData(section, "matches", String(image.matches.length));
  setData(section, "diagnostics", String(image.diagnostics.length));

  section.append(
    headerNode(owner, image),
    matchesNode(owner, image),
    diagnosticsNode(owner, image),
  );
  if (image.stages.length > 0) {
    section.append(stagesNode(owner, image));
  }
  target.replaceChildren(section);
}

function headerNode(owner: Document, image: IndexImage): HTMLElement {
  const header = element(owner, "header", "index-header");
  setData(header, "projectId", image.projectId ?? "");
  setData(header, "generation", String(image.generation));

  const title = element(owner, "h2", "index-title");
  title.textContent = "Index";

  const status = element(owner, "span", "index-status quality-status job-status");
  status.textContent = image.status.label;
  setData(status, "status", image.status.status);
  setData(status, "jobStatus", image.jobStatus ?? image.status.status);

  header.append(title);
  if (image.projectId !== null) {
    const project = element(owner, "span", "index-project project-id");
    project.textContent = image.projectId;
    setData(project, "projectId", image.projectId);
    header.append(project);
  }
  if (image.query.query !== undefined && image.query.query !== null) {
    const query = element(owner, "code", "index-query query-text");
    query.textContent = image.query.query;
    setData(query, "query", image.query.query);
    header.append(query);
  }
  if (image.query.ref !== undefined && image.query.ref !== null) {
    const ref = element(owner, "code", "index-ref query-ref");
    ref.textContent = image.query.ref;
    setData(ref, "ref", image.query.ref);
    header.append(ref);
  }
  header.append(status);
  return header;
}

function matchesNode(owner: Document, image: IndexImage): HTMLElement {
  const section = element(owner, "section", "index-matches search-results");
  setData(section, "count", String(image.matches.length));
  setData(section, "empty", image.matches.length === 0 ? "true" : "false");
  setData(section, "projectId", image.projectId ?? "");

  const heading = element(owner, "h3", "index-matches-title");
  heading.textContent = `Matches ${String(image.matches.length)}`;
  section.append(heading);

  if (image.matches.length === 0) {
    const empty = element(
      owner,
      "p",
      "index-empty index-matches-empty matches-empty search-empty index-results-empty",
    );
    empty.textContent = "No index matches for this query.";
    setData(empty, "empty", "true");
    setData(empty, "count", "0");
    section.append(empty);
    return section;
  }

  const list = element(owner, "ul", "index-match-list");
  image.matches.forEach((match, index) => {
    list.append(matchNode(owner, match, image, index));
  });
  section.append(list);
  return section;
}

function matchNode(
  owner: Document,
  match: IndexMatchView,
  image: IndexImage,
  index: number,
): HTMLElement {
  const item = element(
    owner,
    "li",
    "index-match index-hit index-result code-search-hit search-hit",
  );
  setData(item, "index", String(index));
  setData(item, "path", match.path);
  setData(item, "projectId", match.projectId ?? image.projectId ?? "");
  setData(item, "symbolId", match.symbolId);
  setData(item, "symbol", match.symbol);
  setData(item, "rank", match.rank === null ? "" : String(match.rank));
  if (match.line !== null) {
    setData(item, "line", String(match.line));
    setData(item, "lineStart", String(match.line));
  }
  if (match.endLine !== null) {
    setData(item, "lineEnd", String(match.endLine));
  }
  if (match.column !== null) {
    setData(item, "column", String(match.column));
  }
  if (match.ref !== null) {
    setData(item, "ref", match.ref);
  }

  const navigation = navigationOf(
    match,
    match.projectId ?? image.projectId,
    image.generation,
  );
  setData(item, "href", navigation.href);
  setData(item, "nav", JSON.stringify(navigation));

  const location = element(
    owner,
    "a",
    "index-match-location index-location index-navigation nav-link index-match-path match-path search-hit-path",
  );
  location.textContent = locationText(match.path, match.line, match.endLine);
  setHref(location, navigation.href);
  setData(location, "path", match.path);
  setData(location, "projectId", navigation.projectId ?? "");
  setData(location, "href", navigation.href);
  if (match.line !== null) {
    setData(location, "line", String(match.line));
    setData(location, "lineStart", String(match.line));
  }
  if (match.endLine !== null) {
    setData(location, "lineEnd", String(match.endLine));
  }
  item.append(location);

  if (match.symbolId.length > 0) {
    const symbol = element(owner, "code", "index-symbol symbol-id");
    symbol.textContent = match.symbolId;
    setData(symbol, "symbolId", match.symbolId);
    item.append(symbol);
  }
  if (match.symbol.length > 0) {
    const symbol = element(owner, "span", "index-symbol-name");
    symbol.textContent = match.symbol;
    setData(symbol, "symbol", match.symbol);
    item.append(symbol);
  }
  if (match.snippet.length > 0) {
    const snippet = element(owner, "code", "index-snippet code-snippet");
    snippet.textContent = match.snippet;
    setData(snippet, "path", match.path);
    if (match.line !== null) {
      setData(snippet, "line", String(match.line));
    }
    item.append(snippet);
  }
  if (match.rank !== null) {
    const rank = element(owner, "span", "index-rank rank");
    rank.textContent = String(match.rank);
    setData(rank, "rank", String(match.rank));
    item.append(rank);
  }
  return item;
}

function diagnosticsNode(owner: Document, image: IndexImage): HTMLElement {
  const section = element(
    owner,
    "section",
    "index-diagnostics quality-diagnostics diagnostics",
  );
  setData(section, "count", String(image.diagnostics.length));
  setData(
    section,
    "empty",
    image.diagnostics.length === 0 ? "true" : "false",
  );
  setData(section, "status", image.status.status);
  setData(section, "projectId", image.projectId ?? "");

  const heading = element(owner, "h3", "index-diagnostics-title");
  heading.textContent = `Diagnostics ${String(image.diagnostics.length)}`;
  section.append(heading);

  if (image.diagnostics.length === 0) {
    const empty = element(
      owner,
      "p",
      "index-diagnostics-empty diagnostics-empty",
    );
    empty.textContent = "No diagnostics in this profile.";
    setData(empty, "empty", "true");
    section.append(empty);
    return section;
  }

  const list = element(owner, "ul", "index-diagnostic-list");
  image.diagnostics.forEach((diagnostic, index) => {
    list.append(diagnosticNode(owner, diagnostic, image, index));
  });
  section.append(list);
  return section;
}

function diagnosticNode(
  owner: Document,
  diagnostic: IndexDiagnosticView,
  image: IndexImage,
  index: number,
): HTMLElement {
  const severity = token(diagnostic.severity);
  const item = element(
    owner,
    "li",
    `index-diagnostic diagnostic quality-finding finding${severity.length > 0 ? ` severity-${severity}` : ""}`,
  );
  setData(item, "index", String(index));
  setData(item, "path", diagnostic.path);
  setData(item, "projectId", diagnostic.projectId ?? image.projectId ?? "");
  setData(item, "severity", diagnostic.severity);
  setData(item, "tool", diagnostic.tool);
  setData(item, "category", diagnostic.category);
  setData(item, "rule", diagnostic.rule);
  setData(item, "stage", diagnostic.stage);
  setData(item, "status", diagnostic.status);
  if (diagnostic.line !== null) {
    setData(item, "line", String(diagnostic.line));
    setData(item, "lineStart", String(diagnostic.line));
    setData(item, "lineEnd", String(diagnostic.line));
  }
  if (diagnostic.column !== null) {
    setData(item, "column", String(diagnostic.column));
  }

  const navigation = navigationOf(
    diagnostic,
    diagnostic.projectId ?? image.projectId,
    image.generation,
  );
  setData(item, "href", navigation.href);
  setData(item, "nav", JSON.stringify(navigation));

  const severityNode = element(
    owner,
    "span",
    `index-diagnostic-severity severity quality-severity severity-${severity}`,
  );
  severityNode.textContent = diagnostic.severity;
  setData(severityNode, "severity", diagnostic.severity);
  item.append(severityNode);

  const location = element(
    owner,
    "a",
    "index-diagnostic-location index-diagnostic-path diagnostic-path index-location index-navigation nav-link",
  );
  location.textContent = locationText(
    diagnostic.path,
    diagnostic.line,
    diagnostic.line,
  );
  setHref(location, navigation.href);
  setData(location, "path", diagnostic.path);
  setData(location, "projectId", navigation.projectId ?? "");
  setData(location, "severity", diagnostic.severity);
  setData(location, "href", navigation.href);
  if (diagnostic.line !== null) {
    setData(location, "line", String(diagnostic.line));
    setData(location, "lineStart", String(diagnostic.line));
    setData(location, "lineEnd", String(diagnostic.line));
  }
  item.append(location);

  if (diagnostic.tool.length > 0) {
    const tool = element(owner, "span", "index-diagnostic-tool");
    tool.textContent = diagnostic.tool;
    setData(tool, "tool", diagnostic.tool);
    item.append(tool);
  }
  if (diagnostic.rule.length > 0) {
    const rule = element(owner, "code", "index-diagnostic-rule");
    rule.textContent = diagnostic.rule;
    setData(rule, "rule", diagnostic.rule);
    item.append(rule);
  }
  if (diagnostic.message.length > 0) {
    const message = element(owner, "span", "index-diagnostic-message");
    message.textContent = diagnostic.message;
    setData(message, "message", diagnostic.message);
    item.append(message);
  }
  if (diagnostic.snippet.length > 0) {
    const snippet = element(owner, "code", "index-diagnostic-snippet");
    snippet.textContent = diagnostic.snippet;
    item.append(snippet);
  }
  if (diagnostic.expected !== null || diagnostic.actual !== null) {
    const expected = element(owner, "div", "index-diagnostic-expected");
    expected.textContent = `expected: ${diagnostic.expected ?? ""}`;
    const actual = element(owner, "div", "index-diagnostic-actual");
    actual.textContent = `actual: ${diagnostic.actual ?? ""}`;
    item.append(expected, actual);
  }
  if (diagnostic.fixHint !== null && diagnostic.fixHint.length > 0) {
    const fix = element(owner, "div", "index-diagnostic-fix");
    fix.textContent = diagnostic.fixHint;
    item.append(fix);
  }
  return item;
}

function stagesNode(owner: Document, image: IndexImage): HTMLElement {
  const section = element(owner, "section", "index-stages quality-stages");
  setData(section, "count", String(image.stages.length));
  setData(section, "status", image.status.status);

  const heading = element(owner, "h3", "index-stages-title");
  heading.textContent = "Profile stages";
  section.append(heading);

  const list = element(owner, "ul", "index-stage-list");
  for (const stage of image.stages) {
    const item = element(owner, "li", "index-stage quality-stage");
    setData(item, "name", stage.name);
    setData(item, "status", stage.status);
    setData(item, "findings", String(stage.findings.length));
    if (stage.exitCode !== null) {
      setData(item, "exitCode", String(stage.exitCode));
    }

    const name = element(owner, "span", "index-stage-name");
    name.textContent = stage.name;
    setData(name, "name", stage.name);

    const status = element(
      owner,
      "span",
      `index-stage-status quality-stage-status status-${token(stage.status)}`,
    );
    status.textContent = stage.label;
    setData(status, "status", stage.status);

    item.append(name, status);
    if (stage.exitCode !== null) {
      const exit = element(owner, "span", "index-stage-exit");
      exit.textContent = `exit ${String(stage.exitCode)}`;
      setData(exit, "exitCode", String(stage.exitCode));
      item.append(exit);
    }
    if (stage.output.length > 0) {
      const output = element(owner, "code", "index-stage-output");
      output.textContent = stage.output;
      item.append(output);
    }
    list.append(item);
  }
  section.append(list);
  return section;
}

function locationText(
  path: string,
  line: number | null,
  endLine: number | null,
): string {
  const name = path.length > 0 ? path : "(unknown)";
  if (line === null) {
    return name;
  }
  if (endLine !== null && endLine > line) {
    return `${name}:${String(line)}-${String(endLine)}`;
  }
  return `${name}:${String(line)}`;
}

function hrefFor(
  path: string,
  lineStart: number | null,
  lineEnd: number | null,
): string {
  const base = path.length > 0 ? path : "(unknown)";
  if (lineStart === null) {
    return `#${base}`;
  }
  if (lineEnd !== null && lineEnd > lineStart) {
    return `#${base}:${String(lineStart)}-${String(lineEnd)}`;
  }
  return `#${base}:${String(lineStart)}`;
}

function firstText(
  record: RawRecord | null,
  names: readonly string[],
): string | null {
  if (record === null) {
    return null;
  }
  for (const name of names) {
    const value = record[name];
    if (typeof value === "string" && value.trim().length > 0) {
      return value;
    }
    if (typeof value === "number" && Number.isFinite(value)) {
      return String(value);
    }
  }
  return null;
}

function firstInteger(
  record: RawRecord | null,
  names: readonly string[],
): number | null {
  if (record === null) {
    return null;
  }
  for (const name of names) {
    const value = record[name];
    const parsed = positiveInteger(value);
    if (parsed !== null) {
      return parsed;
    }
  }
  return null;
}

function positiveInteger(value: unknown): number | null {
  if (typeof value === "number" && Number.isSafeInteger(value) && value >= 1) {
    return value;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const parsed = Number(value.trim());
    if (Number.isSafeInteger(parsed) && parsed >= 1) {
      return parsed;
    }
  }
  return null;
}

function firstNumber(
  record: RawRecord | null,
  names: readonly string[],
): number | null {
  if (record === null) {
    return null;
  }
  for (const name of names) {
    const value = record[name];
    if (
      typeof value === "number" &&
      Number.isFinite(value) &&
      value >= 0
    ) {
      return value;
    }
    if (typeof value === "string" && value.trim().length > 0) {
      const parsed = Number(value.trim());
      if (Number.isFinite(parsed) && parsed >= 0) {
        return parsed;
      }
    }
  }
  return null;
}

function asRecord(value: unknown): RawRecord | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as RawRecord)
    : null;
}

function safeGeneration(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 0;
}

function token(value: string): string {
  return value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_");
}

function isScopedPath(path: string): boolean {
  if (typeof path !== "string" || path.length === 0) {
    return false;
  }
  if (path.includes("\x00") || path.includes("\\")) {
    return false;
  }
  if (path.startsWith("/") || path.startsWith("~")) {
    return false;
  }
  return !path.split("/").includes("..");
}

function isRootLike(value: unknown): value is HTMLElement {
  const record = asRecord(value);
  return (
    record !== null &&
    typeof record["replaceChildren"] === "function" &&
    typeof record["ownerDocument"] === "object"
  );
}

function element(
  owner: Document,
  tag: string,
  className: string,
): HTMLElement {
  const node = owner.createElement(tag);
  node.className = className;
  return node;
}

function setData(
  node: HTMLElement,
  name: string,
  value: string,
): void {
  const dataset = node.dataset as Record<string, string> | undefined;
  if (dataset !== undefined) {
    dataset[name] = value;
  }
}

function setHref(node: HTMLElement, href: string): void {
  (node as unknown as { href: string }).href = href;
}

function requireRoot(value: HTMLElement | null | undefined): HTMLElement {
  if (
    value === null ||
    value === undefined ||
    typeof value.replaceChildren !== "function" ||
    typeof value.ownerDocument !== "object"
  ) {
    throw new TypeError("Index view requires a DOM root element");
  }
  return value;
}

function defaultIndexRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new ReferenceError(
      "renderIndexMatches needs a root element when no document exists",
    );
  }
  const found = document.querySelector<HTMLElement>(
    "#index, [data-index], #search, [data-search], #quality, [data-quality]",
  );
  if (found !== null && typeof found.replaceChildren === "function") {
    return found;
  }
  if (
    document.body !== null &&
    typeof document.body.replaceChildren === "function"
  ) {
    return document.body;
  }
  throw new ReferenceError("No Index host element was found");
}

export const FINDING_SEVERITIES = SEVERITY_ORDER;
