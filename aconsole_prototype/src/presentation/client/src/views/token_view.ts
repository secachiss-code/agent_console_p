/**
 * Token view: show confirmed D16 usage totals for one scoped slice.
 *
 * A usage response is addressed by its filter: project, session, provider,
 * period, and the selected dimension. The view never adds counters from
 * different rows. It renders the server totals of the matching row (or rows)
 * verbatim, so a project slice cannot silently include a foreign project and
 * a provider slice cannot be re-summed into a different number.
 *
 * The panel keeps a monotonic selection generation. `select` starts a request
 * and returns the token that must be passed back with its response; `showUsage`
 * accepts the response only while that token still owns the panel. A slow
 * response for an earlier slice is refused before any DOM work and the current
 * slice stays on screen. `renderUsage` is the direct one-response entry point
 * for callers that already hold the confirmed totals.
 *
 * An absent response or a row with no counters is an explicit empty state,
 * never an invented 0% cache share. The cache read percentage is taken from
 * the server when present, otherwise it follows the D16 rule
 * `cache_read / total_input * 100`, where the total includes cache reads and
 * writes; a zero denominator has no share and is shown as an em dash. A zero
 * row marked `confirmed` comes from a source that was read and is shown as 0.
 */

export const USAGE_DIMENSIONS = [
  "project",
  "session",
  "provider",
  "period",
] as const;

export type UsageDimension = (typeof USAGE_DIMENSIONS)[number];

export type UsageRefusal =
  | "invalid-query"
  | "invalid-usage"
  | "stale-filter"
  | "not-selected"
  | "scope-mismatch"
  | "foreign-project"
  | "stale-usage";

export interface UsagePeriodView {
  readonly key?: string;
  readonly periodKey?: string;
  readonly period_key?: string;
  readonly id?: string;
  readonly label?: string;
  readonly name?: string;
  readonly kind?: string;
  readonly windowKind?: string;
  readonly window_kind?: string;
  readonly bucket?: string;
  readonly startEpochMs?: number | string;
  readonly start_epoch_ms?: number | string;
  readonly endEpochMs?: number | string;
  readonly end_epoch_ms?: number | string;
  readonly start?: number | string;
  readonly end?: number | string;
  readonly from?: number | string;
  readonly to?: number | string;
  readonly [key: string]: unknown;
}

/** One server-side filter. Only these dimensions define a usage slice. */
export interface UsageQuery {
  readonly dimension?: UsageDimension | string;
  readonly slice?: UsageDimension | string;
  readonly scope?: UsageDimension | string;
  readonly groupBy?: UsageDimension | string;
  readonly group_by?: UsageDimension | string;
  readonly sliceBy?: UsageDimension | string;
  readonly slice_by?: UsageDimension | string;
  readonly measure?: UsageDimension | string;
  readonly measurement?: UsageDimension | string;
  readonly projectId?: string;
  readonly project_id?: string;
  readonly project?: string;
  readonly sessionId?: string;
  readonly session_id?: string;
  readonly session?: string;
  readonly providerId?: string;
  readonly provider_id?: string;
  readonly provider?: string;
  readonly agentKind?: string;
  readonly agent_kind?: string;
  readonly agent?: string;
  readonly period?: string | number | UsagePeriodView | null;
  readonly periodKey?: string;
  readonly period_key?: string;
  readonly window?: string | number | UsagePeriodView | null;
  readonly timeWindow?: string | number | UsagePeriodView | null;
  readonly time_window?: string | number | UsagePeriodView | null;
  readonly bucket?: string | number | UsagePeriodView | null;
  readonly startEpochMs?: number | string;
  readonly start_epoch_ms?: number | string;
  readonly endEpochMs?: number | string;
  readonly end_epoch_ms?: number | string;
  readonly generation?: number;
  readonly requestGeneration?: number;
  readonly request_generation?: number;
  readonly queryGeneration?: number;
  readonly query_generation?: number;
  readonly selectionGeneration?: number;
  readonly selection_generation?: number;
  readonly requestId?: string;
  readonly request_id?: string;
  readonly queryId?: string;
  readonly query_id?: string;
  readonly filterId?: string;
  readonly filter_id?: string;
  readonly [key: string]: unknown;
}

/** A token returned by `select`; pass it back with the matching response. */
export interface UsageQueryToken extends UsageQuery {
  readonly generation: number;
  readonly queryKey: string;
}

/** Server totals for one project, session, provider, or period slice. */
export interface UsageTotals {
  readonly projectId?: string;
  readonly project_id?: string;
  readonly project?: string;
  readonly sessionId?: string;
  readonly session_id?: string;
  readonly session?: string;
  readonly providerId?: string;
  readonly provider_id?: string;
  readonly provider?: string;
  readonly agentKind?: string;
  readonly agent_kind?: string;
  readonly agent?: string;
  readonly period?: string | number | UsagePeriodView | null;
  readonly periodKey?: string;
  readonly period_key?: string;
  readonly window?: string | number | UsagePeriodView | null;
  readonly timeWindow?: string | number | UsagePeriodView | null;
  readonly time_window?: string | number | UsagePeriodView | null;
  readonly bucket?: string | number | UsagePeriodView | null;
  readonly eventCount?: number | string;
  readonly event_count?: number | string;
  readonly events?: number | string;
  readonly freshInputTokens?: number | string;
  readonly fresh_input_tokens?: number | string;
  readonly freshInput?: number | string;
  readonly fresh_input?: number | string;
  readonly inputTokens?: number | string;
  readonly input_tokens?: number | string;
  readonly cacheReadTokens?: number | string;
  readonly cache_read_tokens?: number | string;
  readonly cacheRead?: number | string;
  readonly cache_read?: number | string;
  readonly cacheWriteTokens?: number | string;
  readonly cache_write_tokens?: number | string;
  readonly cacheWrite?: number | string;
  readonly cache_write?: number | string;
  readonly outputTokens?: number | string;
  readonly output_tokens?: number | string;
  readonly output?: number | string;
  readonly mcpCalls?: number | string;
  readonly mcp_calls?: number | string;
  readonly mcpBytes?: number | string;
  readonly mcp_bytes?: number | string;
  readonly costUsdEst?: number | string | null;
  readonly cost_usd_est?: number | string | null;
  readonly costUsd?: number | string | null;
  readonly cost_usd?: number | string | null;
  readonly totalInputTokens?: number | string;
  readonly total_input_tokens?: number | string;
  readonly totalTokens?: number | string;
  readonly total_tokens?: number | string;
  readonly cacheReadPct?: number | string | null;
  readonly cache_read_pct?: number | string | null;
  readonly cacheReadPercent?: number | string | null;
  readonly cache_read_percent?: number | string | null;
  readonly cachePct?: number | string | null;
  readonly cache_pct?: number | string | null;
  readonly key?: string;
  readonly id?: string;
  readonly sliceKey?: string;
  readonly slice_key?: string;
  readonly label?: string;
  readonly name?: string;
  readonly title?: string;
  readonly dimension?: UsageDimension | string;
  readonly slice?: UsageDimension | string;
  readonly empty?: boolean;
  readonly noData?: boolean;
  readonly no_data?: boolean;
  readonly stale?: boolean;
  readonly isStale?: boolean;
  readonly is_stale?: boolean;
  readonly confirmed?: boolean;
  readonly status?: string;
  readonly state?: string;
  readonly byProject?: UsageRows;
  readonly by_project?: UsageRows;
  readonly usageByProject?: UsageRows;
  readonly usage_by_project?: UsageRows;
  readonly bySession?: UsageRows;
  readonly by_session?: UsageRows;
  readonly usageBySession?: UsageRows;
  readonly usage_by_session?: UsageRows;
  readonly byProvider?: UsageRows;
  readonly by_provider?: UsageRows;
  readonly usageByProvider?: UsageRows;
  readonly usage_by_provider?: UsageRows;
  readonly byPeriod?: UsageRows;
  readonly by_period?: UsageRows;
  readonly usageByPeriod?: UsageRows;
  readonly usage_by_period?: UsageRows;
  readonly totals?: UsageTotals;
  readonly usage?: UsageTotals;
  readonly aggregate?: UsageTotals;
  readonly counters?: UsageTotals;
  readonly [key: string]: unknown;
}

export type UsageRows =
  | readonly UsageTotals[]
  | Readonly<Record<string, UsageTotals>>;

export type UsageInput = UsageTotals | UsageRows | null | undefined;

/** One normalized server row. Counter values are never combined here. */
export interface UsageSliceTotals {
  readonly dimension: UsageDimension | null;
  readonly key: string;
  readonly label: string;
  readonly projectId: string | null;
  readonly sessionId: string | null;
  readonly providerId: string | null;
  readonly periodKey: string | null;
  readonly eventCount: number;
  readonly freshInputTokens: number;
  readonly cacheReadTokens: number;
  readonly cacheWriteTokens: number;
  readonly outputTokens: number;
  readonly totalInputTokens: number;
  readonly totalTokens: number;
  readonly mcpCalls: number;
  readonly mcpBytes: number;
  readonly costUsdEst: number | null;
  readonly cacheReadPct: number | null;
  readonly empty: boolean;
}

export interface AppliedUsage {
  readonly query: UsageQueryToken;
  readonly dimension: UsageDimension;
  readonly rows: readonly UsageSliceTotals[];
  readonly empty: boolean;
  readonly generation: number;
}

type RawRecord = Readonly<Record<string, unknown>>;

interface NormalizedQuery {
  readonly projectId: string | null;
  readonly sessionId: string | null;
  readonly providerId: string | null;
  readonly periodKey: string | null;
  readonly dimension: UsageDimension | null;
  readonly generation: number | null;
  readonly requestId: string | null;
  readonly queryKey: string;
}

interface NormalizedRow extends UsageSliceTotals {
  readonly dimensionSource: "explicit" | "inferred" | "none";
  readonly stale: boolean;
}

interface ResolvedRows {
  readonly rows: readonly NormalizedRow[];
  readonly dimension: UsageDimension | null;
  readonly collection: boolean;
  readonly invalid: boolean;
  readonly stale: boolean;
}

interface FilteredRows {
  readonly rows: readonly NormalizedRow[];
  readonly foreignProject: boolean;
  readonly scopeMismatch: boolean;
}

interface NumericRead {
  readonly present: boolean;
  readonly value: number | null;
  readonly valid: boolean;
}

interface NumericOptions {
  readonly integer?: boolean;
}

const DIMENSION_FIELDS = [
  "dimension",
  "slice",
  "scope",
  "groupBy",
  "group_by",
  "sliceBy",
  "slice_by",
  "measure",
  "measurement",
] as const;

const PROJECT_FIELDS = ["projectId", "project_id", "project"] as const;
const SESSION_FIELDS = [
  "sessionId",
  "session_id",
  "session",
  "providerSessionId",
  "provider_session_id",
] as const;
const PROVIDER_FIELDS = [
  "providerId",
  "provider_id",
  "provider",
  "agentKind",
  "agent_kind",
  "agent",
] as const;
const PERIOD_FIELDS = [
  "period",
  "periodKey",
  "period_key",
  "window",
  "timeWindow",
  "time_window",
  "bucket",
] as const;
const GENERATION_FIELDS = [
  "generation",
  "requestGeneration",
  "request_generation",
  "queryGeneration",
  "query_generation",
  "selectionGeneration",
  "selection_generation",
] as const;
const REQUEST_FIELDS = [
  "requestId",
  "request_id",
  "queryId",
  "query_id",
  "filterId",
  "filter_id",
] as const;
const KEY_FIELDS = [
  "key",
  "id",
  "sliceKey",
  "slice_key",
  "label",
  "name",
  "title",
] as const;

const EVENT_FIELDS = [
  "eventCount",
  "event_count",
  "events",
  "eventTotal",
  "event_total",
] as const;
const FRESH_INPUT_FIELDS = [
  "freshInputTokens",
  "fresh_input_tokens",
  "freshInput",
  "fresh_input",
  "inputTokens",
  "input_tokens",
] as const;
const CACHE_READ_FIELDS = [
  "cacheReadTokens",
  "cache_read_tokens",
  "cacheRead",
  "cache_read",
] as const;
const CACHE_WRITE_FIELDS = [
  "cacheWriteTokens",
  "cache_write_tokens",
  "cacheWrite",
  "cache_write",
] as const;
const OUTPUT_FIELDS = ["outputTokens", "output_tokens", "output"] as const;
const MCP_CALL_FIELDS = ["mcpCalls", "mcp_calls"] as const;
const MCP_BYTE_FIELDS = ["mcpBytes", "mcp_bytes"] as const;
const COST_FIELDS = [
  "costUsdEst",
  "cost_usd_est",
  "costUsd",
  "cost_usd",
] as const;
const TOTAL_INPUT_FIELDS = [
  "totalInputTokens",
  "total_input_tokens",
] as const;
const TOTAL_TOKEN_FIELDS = ["totalTokens", "total_tokens"] as const;
const CACHE_PCT_FIELDS = [
  "cacheReadPct",
  "cache_read_pct",
  "cacheReadPercent",
  "cache_read_percent",
  "cachePct",
  "cache_pct",
] as const;
const NESTED_COUNTER_FIELDS = [
  "totals",
  "usage",
  "aggregate",
  "counters",
] as const;

const COLLECTION_FIELDS: Readonly<
  Record<UsageDimension, readonly string[]>
> = {
  project: [
    "byProject",
    "by_project",
    "usageByProject",
    "usage_by_project",
    "projects",
  ],
  session: [
    "bySession",
    "by_session",
    "usageBySession",
    "usage_by_session",
    "sessions",
  ],
  provider: [
    "byProvider",
    "by_provider",
    "usageByProvider",
    "usage_by_provider",
    "providers",
  ],
  period: [
    "byPeriod",
    "by_period",
    "usageByPeriod",
    "usage_by_period",
    "periods",
  ],
};

const DIMENSION_LABELS: Readonly<Record<UsageDimension, string>> = {
  project: "Project",
  session: "Session",
  provider: "Provider",
  period: "Period",
};

const DIMENSION_ORDER: readonly UsageDimension[] = [
  "provider",
  "session",
  "project",
  "period",
];

/**
 * Panel bound to one root. `select` is the request token, `showUsage` applies
 * exactly one matching response, and `renderUsage` is the direct entry point.
 */
export class UsageView {
  private readonly root: HTMLElement;

  private selectedValue: NormalizedQuery | null = null;

  private appliedValue: AppliedUsage | null = null;

  private generationValue = 0;

  private refusalValue: UsageRefusal | null = null;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
  }

  /** The latest requested filter and its generation, or null. */
  get selectedQuery(): UsageQueryToken | null {
    return this.selectedValue === null ? null : tokenOf(this.selectedValue);
  }

  get currentQuery(): UsageQueryToken | null {
    return this.selectedQuery;
  }

  get selectedDimension(): UsageDimension | null {
    return this.selectedValue?.dimension ?? null;
  }

  get dimension(): UsageDimension | null {
    return this.appliedValue?.dimension ?? this.selectedDimension;
  }

  get selectionGeneration(): number {
    return this.selectedValue?.generation ?? this.generationValue;
  }

  /** The accepted image, including an explicit empty image. */
  get snapshot(): AppliedUsage | null {
    return this.appliedValue;
  }

  get applied(): AppliedUsage | null {
    return this.appliedValue;
  }

  get currentUsage(): AppliedUsage | null {
    return this.appliedValue;
  }

  get rows(): readonly UsageSliceTotals[] {
    return this.appliedValue?.rows ?? [];
  }

  get totals(): UsageSliceTotals | null {
    return this.appliedValue?.rows[0] ?? null;
  }

  get total(): UsageSliceTotals | null {
    return this.totals;
  }

  get usage(): UsageSliceTotals | null {
    return this.totals;
  }

  get empty(): boolean {
    return this.appliedValue === null || this.appliedValue.empty;
  }

  get lastRefusal(): UsageRefusal | null {
    return this.refusalValue;
  }

  get refusal(): UsageRefusal | null {
    return this.refusalValue;
  }

  /**
   * Start one request for `query`.
   *
   * The generation is monotonic even when the caller supplies an older
   * generation by mistake. Selecting a new slice never clears the image that
   * is currently on screen.
   */
  select(query: UsageQuery): UsageQueryToken {
    const normalized = normalizeQuery(query);
    if (normalized === null) {
      this.refusalValue = "invalid-query";
      throw new TypeError("Usage query must name a known slice");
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

  beginQuery(query: UsageQuery): UsageQueryToken {
    return this.select(query);
  }

  requestQuery(query: UsageQuery): UsageQueryToken {
    return this.select(query);
  }

  query(query: UsageQuery): UsageQueryToken {
    return this.select(query);
  }

  request(query: UsageQuery): UsageQueryToken {
    return this.select(query);
  }

  /** Start a new request on another dimension, keeping the current filters. */
  selectDimension(
    dimension: UsageDimension | string,
    base?: UsageQuery,
  ): UsageQueryToken {
    const normalized = normalizeDimension(dimension);
    if (normalized === null) {
      this.refusalValue = "invalid-query";
      throw new TypeError("Usage dimension must be project, session, provider, or period");
    }
    const next: Record<string, unknown> = {
      ...(base ?? this.selectedQuery ?? {}),
    };
    delete next["generation"];
    delete next["queryKey"];
    next["dimension"] = normalized;
    return this.select(next);
  }

  switchDimension(
    dimension: UsageDimension | string,
    base?: UsageQuery,
  ): UsageQueryToken {
    return this.selectDimension(dimension, base);
  }

  /**
   * Apply one response if its token still owns the panel.
   *
   * A malformed token, an older generation, a different filter at the current
   * generation, a foreign project, or an unconfirmed/stale row is refused
   * before the DOM is touched. The previous image and its rows stay intact.
   */
  showUsage(
    selection: UsageQuery | UsageQueryToken,
    usage: UsageInput,
  ): boolean {
    const requested = normalizeQuery(selection);
    if (requested === null) {
      this.refusalValue = "invalid-query";
      return false;
    }

    const current = this.selectedValue;
    let generation = requested.generation;
    if (generation === null) {
      if (current !== null && requested.queryKey !== current.queryKey) {
        this.refusalValue = "not-selected";
        return false;
      }
      generation = current?.generation ?? this.generationValue;
    }
    if (!safeGeneration(generation)) {
      this.refusalValue = "invalid-query";
      return false;
    }
    if (current !== null) {
      const currentGeneration = current.generation ?? 0;
      if (generation < currentGeneration) {
        this.refusalValue = "stale-filter";
        return false;
      }
      if (
        generation === currentGeneration &&
        requested.queryKey !== current.queryKey
      ) {
        this.refusalValue = "not-selected";
        return false;
      }
    } else if (generation < this.generationValue) {
      this.refusalValue = "stale-filter";
      return false;
    }

    if (generation > this.generationValue) {
      this.generationValue = generation;
    }
    const selected: NormalizedQuery = { ...requested, generation };
    this.selectedValue = selected;
    return this.applyNormalized(selected, usage);
  }

  apply(
    selection: UsageQuery | UsageQueryToken,
    usage: UsageInput,
  ): boolean {
    return this.showUsage(selection, usage);
  }

  show(
    selection: UsageQuery | UsageQueryToken,
    usage: UsageInput,
  ): boolean {
    return this.showUsage(selection, usage);
  }

  /**
   * Direct render for a response that is already known to be current.
   *
   * An older explicit generation is still refused. A direct call with a new
   * filter starts the next generation, so a later late response for the old
   * token cannot overwrite this image.
   */
  renderUsage(query: UsageQuery, usage: UsageInput): void {
    const normalized = normalizeQuery(query);
    if (normalized === null) {
      this.refusalValue = "invalid-query";
      return;
    }

    const current = this.selectedValue;
    if (
      current !== null &&
      normalized.generation !== null &&
      normalized.generation < (current.generation ?? 0)
    ) {
      this.refusalValue = "stale-filter";
      return;
    }

    let generation = normalized.generation;
    if (generation === null) {
      generation = this.generationValue + 1;
    } else if (
      current !== null &&
      generation === current.generation &&
      normalized.queryKey !== current.queryKey
    ) {
      generation = this.generationValue + 1;
    } else if (generation < this.generationValue) {
      this.refusalValue = "stale-filter";
      return;
    }

    this.generationValue = Math.max(this.generationValue, generation);
    const selected: NormalizedQuery = { ...normalized, generation };
    this.selectedValue = selected;
    this.applyNormalized(selected, usage);
  }

  render(query: UsageQuery, usage: UsageInput): void {
    this.renderUsage(query, usage);
  }

  /** Remove the image and reset the request generation. */
  clear(): void {
    this.selectedValue = null;
    this.appliedValue = null;
    this.generationValue = 0;
    this.refusalValue = null;
    this.root.replaceChildren();
  }

  private applyNormalized(
    selection: NormalizedQuery,
    usage: UsageInput,
  ): boolean {
    const resolved = resolveRows(usage, selection.dimension);
    if (resolved.invalid) {
      this.refusalValue = "invalid-usage";
      return false;
    }
    if (resolved.stale) {
      this.refusalValue = "stale-usage";
      return false;
    }

    const filtered = filterForQuery(resolved.rows, selection);
    if (resolved.rows.length > 0 && filtered.rows.length === 0) {
      this.refusalValue = filtered.foreignProject
        ? "foreign-project"
        : "scope-mismatch";
      return false;
    }

    const dimension =
      selection.dimension ??
      resolved.dimension ??
      inferDimensionFromRows(resolved.rows) ??
      "project";

    for (const row of filtered.rows) {
      if (
        row.dimensionSource === "explicit" &&
        row.dimension !== null &&
        row.dimension !== dimension
      ) {
        this.refusalValue = "scope-mismatch";
        return false;
      }
    }

    const rows = filtered.rows.filter((row) => !row.empty);
    const applied: AppliedUsage = {
      query: tokenOf(selection),
      dimension,
      rows,
      empty: rows.length === 0,
      generation: selection.generation ?? 0,
    };
    this.appliedValue = applied;
    this.refusalValue = null;
    renderUsageImage(this.root, applied);
    return true;
  }
}

const sharedViews = new WeakMap<HTMLElement, UsageView>();

/**
 * Render one confirmed usage response into `root`, `#tokens`, or
 * `[data-tokens]`.
 *
 * The contract form is `renderUsage(query, usage)`. For the snippet form
 * `renderUsage(snapshot.usageByProvider)` a provider-keyed map, array, or a
 * totals object with `byProvider` is accepted as well; the matching dimension
 * is detected from the data.
 */
export function renderUsage(
  query: UsageQuery,
  usage: UsageInput,
  root?: HTMLElement | null,
): void;
export function renderUsage(
  usage: UsageInput,
  root?: HTMLElement | null,
): void;
export function renderUsage(
  queryOrUsage: UsageQuery | UsageInput,
  usageOrRoot?: UsageInput | HTMLElement | null,
  maybeRoot?: HTMLElement | null,
): void {
  if (isRootLike(usageOrRoot)) {
    renderUsageSnapshot(queryOrUsage as UsageInput, usageOrRoot);
    return;
  }
  if (usageOrRoot === undefined) {
    if (looksLikeQuery(queryOrUsage) && !looksLikeUsageInput(queryOrUsage)) {
      sharedView(maybeRoot).renderUsage(queryOrUsage as UsageQuery, null);
    } else {
      renderUsageSnapshot(queryOrUsage as UsageInput, maybeRoot);
    }
    return;
  }
  if (usageOrRoot === null && looksLikeQuery(queryOrUsage)) {
    sharedView(maybeRoot).renderUsage(queryOrUsage as UsageQuery, null);
    return;
  }
  sharedView(maybeRoot).renderUsage(
    queryOrUsage as UsageQuery,
    usageOrRoot as UsageInput,
  );
}

/** One-argument snapshot form: choose the dimension carried by the data. */
export function renderUsageSnapshot(
  usage: UsageInput,
  root?: HTMLElement | null,
): void {
  if (looksLikeQuery(usage) && !looksLikeUsageInput(usage)) {
    sharedView(root).renderUsage(usage as UsageQuery, null);
    return;
  }
  const dimension = detectInputDimension(usage);
  sharedView(root).renderUsage(
    dimension === null ? {} : { dimension },
    usage,
  );
}

/** Start one request on a shared panel and return its token. */
export function selectUsage(
  query: UsageQuery,
  root?: HTMLElement | null,
): UsageQueryToken {
  return sharedView(root).select(query);
}

/** Apply one response on a shared panel. */
export function showUsage(
  selection: UsageQuery | UsageQueryToken,
  usage: UsageInput,
  root?: HTMLElement | null,
): boolean {
  return sharedView(root).showUsage(selection, usage);
}

/** Start a new request on another dimension on a shared panel. */
export function selectUsageDimension(
  dimension: UsageDimension | string,
  base?: UsageQuery,
  root?: HTMLElement | null,
): UsageQueryToken {
  return sharedView(root).selectDimension(dimension, base);
}

function sharedView(root?: HTMLElement | null): UsageView {
  const target = requireRoot(root ?? defaultUsageRoot());
  let view = sharedViews.get(target);
  if (view === undefined) {
    view = new UsageView(target);
    sharedViews.set(target, view);
  }
  return view;
}

function normalizeQuery(value: unknown): NormalizedQuery | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }

  const rawDimension = fieldValue(record, DIMENSION_FIELDS);
  if (
    rawDimension !== undefined &&
    rawDimension !== null &&
    normalizeDimension(rawDimension) === null
  ) {
    return null;
  }
  const dimension =
    rawDimension === undefined || rawDimension === null
      ? null
      : normalizeDimension(rawDimension);

  const generation = numericField(record, GENERATION_FIELDS, {
    integer: true,
  });
  if (!generation.valid) {
    return null;
  }
  if (
    generation.value !== null &&
    !Number.isSafeInteger(generation.value)
  ) {
    return null;
  }
  if (!rangeFieldsValid(record)) {
    return null;
  }

  const projectId = firstText(record, PROJECT_FIELDS);
  const sessionId = firstText(record, SESSION_FIELDS);
  const providerId = firstText(record, PROVIDER_FIELDS);
  const periodKey = periodKeyOf(record);
  const requestId = firstText(record, REQUEST_FIELDS);
  const query: Omit<NormalizedQuery, "queryKey"> = {
    projectId,
    sessionId,
    providerId,
    periodKey,
    dimension,
    generation: generation.value,
    requestId,
  };
  return { ...query, queryKey: buildQueryKey(query) };
}

function normalizeUsage(
  value: unknown,
  sliceDimension: UsageDimension | null,
  keyHint: string | null,
): NormalizedRow | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }

  let counterSource: RawRecord = record;
  if (!hasAnyCounter(record)) {
    for (const name of NESTED_COUNTER_FIELDS) {
      const nested = asRecord(record[name]);
      if (nested !== null && hasAnyCounter(nested)) {
        counterSource = nested;
        break;
      }
    }
  }

  const rawDimension = fieldValue(record, DIMENSION_FIELDS) ??
    fieldValue(counterSource, DIMENSION_FIELDS);
  let explicitDimension: UsageDimension | null = null;
  if (rawDimension !== undefined && rawDimension !== null) {
    explicitDimension = normalizeDimension(rawDimension);
    if (explicitDimension === null) {
      return null;
    }
  }
  const dimension = explicitDimension ?? sliceDimension;
  const dimensionSource: NormalizedRow["dimensionSource"] =
    explicitDimension !== null
      ? "explicit"
      : sliceDimension !== null
        ? "inferred"
        : "none";
  const hint = keyHint === null || keyHint.length === 0 ? null : keyHint;

  const projectId =
    firstTextFrom([record, counterSource], PROJECT_FIELDS) ??
    (dimension === "project" ? hint : null);
  const sessionId =
    firstTextFrom([record, counterSource], SESSION_FIELDS) ??
    (dimension === "session" ? hint : null);
  const providerId =
    firstTextFrom([record, counterSource], PROVIDER_FIELDS) ??
    (dimension === "provider" ? hint : null);
  const periodKey =
    periodKeyOf(record) ??
    periodKeyOf(counterSource) ??
    (dimension === "period" ? hint : null);

  const eventCount = numericField(counterSource, EVENT_FIELDS, {
    integer: true,
  });
  const freshInput = numericField(counterSource, FRESH_INPUT_FIELDS, {
    integer: true,
  });
  const cacheRead = numericField(counterSource, CACHE_READ_FIELDS, {
    integer: true,
  });
  const cacheWrite = numericField(counterSource, CACHE_WRITE_FIELDS, {
    integer: true,
  });
  const output = numericField(counterSource, OUTPUT_FIELDS, {
    integer: true,
  });
  const mcpCalls = numericField(counterSource, MCP_CALL_FIELDS, {
    integer: true,
  });
  const mcpBytes = numericField(counterSource, MCP_BYTE_FIELDS, {
    integer: true,
  });
  const cost = numericField(counterSource, COST_FIELDS);
  const totalInput = numericField(counterSource, TOTAL_INPUT_FIELDS, {
    integer: true,
  });
  const totalTokens = numericField(counterSource, TOTAL_TOKEN_FIELDS, {
    integer: true,
  });
  const cachePct = numericField(counterSource, CACHE_PCT_FIELDS);
  if (
    !eventCount.valid ||
    !freshInput.valid ||
    !cacheRead.valid ||
    !cacheWrite.valid ||
    !output.valid ||
    !mcpCalls.valid ||
    !mcpBytes.valid ||
    !cost.valid ||
    !totalInput.valid ||
    !totalTokens.valid ||
    !cachePct.valid
  ) {
    return null;
  }

  const freshInputTokens = freshInput.value ?? 0;
  const cacheReadTokens = cacheRead.value ?? 0;
  const cacheWriteTokens = cacheWrite.value ?? 0;
  const outputTokens = output.value ?? 0;
  const derivedInput =
    freshInputTokens + cacheReadTokens + cacheWriteTokens;
  const totalInputTokens = totalInput.value ?? derivedInput;
  const totalOutputTokens = outputTokens;
  const derivedTotal = totalInputTokens + totalOutputTokens;
  const cacheReadPct = cachePct.present
    ? cachePct.value
    : totalInputTokens > 0
      ? round2(cacheReadTokens * 100 / totalInputTokens)
      : null;

  const explicitEmpty =
    record["empty"] === true ||
    record["noData"] === true ||
    record["no_data"] === true ||
    normalizedWord(record["status"]) === "empty" ||
    normalizedWord(record["state"]) === "empty";
  const hasData =
    (eventCount.value ?? 0) > 0 ||
    freshInputTokens > 0 ||
    cacheReadTokens > 0 ||
    cacheWriteTokens > 0 ||
    outputTokens > 0 ||
    (mcpCalls.value ?? 0) > 0 ||
    (mcpBytes.value ?? 0) > 0 ||
    (cost.value ?? 0) > 0 ||
    totalInputTokens > 0 ||
    (totalTokens.value ?? derivedTotal) > 0;
  const stale =
    record["stale"] === true ||
    record["isStale"] === true ||
    record["is_stale"] === true ||
    record["confirmed"] === false ||
    isUnconfirmedStatus(record["status"]);

  const key =
    dimensionValue(dimension, {
      projectId,
      sessionId,
      providerId,
      periodKey,
    }) ??
    firstTextFrom([record, counterSource], KEY_FIELDS) ??
    hint ??
    "all";
  const label =
    firstTextFrom([record, counterSource], ["label", "name", "title"]) ??
    key;

  return {
    dimension,
    dimensionSource,
    key,
    label,
    projectId,
    sessionId,
    providerId,
    periodKey,
    eventCount: eventCount.value ?? 0,
    freshInputTokens,
    cacheReadTokens,
    cacheWriteTokens,
    outputTokens,
    totalInputTokens,
    totalTokens: totalTokens.value ?? derivedTotal,
    mcpCalls: mcpCalls.value ?? 0,
    mcpBytes: mcpBytes.value ?? 0,
    costUsdEst: cost.value,
    cacheReadPct,
    empty: explicitEmpty || (!hasData && record["confirmed"] !== true),
    stale,
  };
}

function resolveRows(
  input: UsageInput,
  requestedDimension: UsageDimension | null,
): ResolvedRows {
  if (input === null || input === undefined) {
    return {
      rows: [],
      dimension: requestedDimension,
      collection: false,
      invalid: false,
      stale: false,
    };
  }
  if (Array.isArray(input)) {
    return rowsFromArray(input, requestedDimension);
  }

  const record = asRecord(input);
  if (record === null) {
    return {
      rows: [],
      dimension: requestedDimension,
      collection: false,
      invalid: true,
      stale: false,
    };
  }

  const collection = findCollection(record, requestedDimension);
  if (collection !== null) {
    return rowsFromCollection(collection.value, collection.dimension);
  }

  if (hasAnyCounter(record) || hasNestedCounters(record)) {
    return rowsFromSingle(record, requestedDimension);
  }
  if (isPlainUsageMap(record)) {
    return rowsFromCollection(record, requestedDimension ?? "provider");
  }
  return rowsFromSingle(record, requestedDimension);
}

function rowsFromArray(
  values: readonly unknown[],
  dimension: UsageDimension | null,
  keyHint: string | null = null,
): ResolvedRows {
  const rows: NormalizedRow[] = [];
  for (const value of values) {
    const row = normalizeUsage(value, dimension, keyHint);
    if (row === null) {
      return {
        rows: [],
        dimension,
        collection: true,
        invalid: true,
        stale: false,
      };
    }
    rows.push(row);
  }
  return {
    rows,
    dimension: dimension ?? inferDimensionFromRows(rows),
    collection: true,
    invalid: false,
    stale: rows.some((row) => isStaleRow(row)),
  };
}

function rowsFromCollection(
  value: unknown,
  dimension: UsageDimension,
): ResolvedRows {
  if (value === null || value === undefined) {
    return {
      rows: [],
      dimension,
      collection: true,
      invalid: false,
      stale: false,
    };
  }
  if (Array.isArray(value)) {
    return rowsFromArray(value, dimension);
  }
  const record = asRecord(value);
  if (record === null) {
    return {
      rows: [],
      dimension,
      collection: true,
      invalid: true,
      stale: false,
    };
  }
  const nestedRows = record["rows"] ?? record["items"];
  if (Array.isArray(nestedRows)) {
    return rowsFromArray(nestedRows, dimension);
  }
  if (hasAnyCounter(record) || hasNestedCounters(record)) {
    return rowsFromArray([record], dimension);
  }

  const rows: NormalizedRow[] = [];
  for (const [key, entry] of Object.entries(record)) {
    if (entry === null || entry === undefined) {
      continue;
    }
    if (Array.isArray(entry)) {
      const nested = rowsFromArray(entry, dimension, key);
      if (nested.invalid) {
        return nested;
      }
      rows.push(...nested.rows);
      continue;
    }
    const row = normalizeUsage(entry, dimension, key);
    if (row === null) {
      return {
        rows: [],
        dimension,
        collection: true,
        invalid: true,
        stale: false,
      };
    }
    rows.push(row);
  }
  return {
    rows,
    dimension,
    collection: true,
    invalid: false,
    stale: rows.some((row) => isStaleRow(row)),
  };
}

function rowsFromSingle(
  record: RawRecord,
  dimension: UsageDimension | null,
): ResolvedRows {
  const row = normalizeUsage(record, dimension, null);
  if (row === null) {
    return {
      rows: [],
      dimension,
      collection: false,
      invalid: true,
      stale: false,
    };
  }
  return {
    rows: [row],
    dimension: dimension ?? row.dimension ?? inferDimensionFromRows([row]),
    collection: false,
    invalid: false,
    stale: isStaleRow(row),
  };
}

function filterForQuery(
  rows: readonly NormalizedRow[],
  query: NormalizedQuery,
): FilteredRows {
  const kept: NormalizedRow[] = [];
  let foreignProject = false;
  let scopeMismatch = false;

  for (const row of rows) {
    if (
      query.projectId !== null &&
      row.projectId !== null &&
      row.projectId !== query.projectId
    ) {
      foreignProject = true;
      continue;
    }
    if (
      query.sessionId !== null &&
      row.sessionId !== null &&
      row.sessionId !== query.sessionId
    ) {
      scopeMismatch = true;
      continue;
    }
    if (
      query.providerId !== null &&
      row.providerId !== null &&
      row.providerId !== query.providerId
    ) {
      scopeMismatch = true;
      continue;
    }
    if (
      query.periodKey !== null &&
      row.periodKey !== null &&
      row.periodKey !== query.periodKey
    ) {
      scopeMismatch = true;
      continue;
    }
    kept.push(row);
  }

  return { rows: kept, foreignProject, scopeMismatch };
}

function renderUsageImage(root: HTMLElement, applied: AppliedUsage): void {
  const owner = root.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Usage root must belong to a document");
  }
  const first = applied.rows[0] ?? null;
  const scope = scopeText(applied.query, applied.rows, applied.dimension);
  const key = `${applied.query.queryKey}#${applied.generation}`;

  root.replaceChildren();
  setData(root, "view", "usage");
  setData(root, "dimension", applied.dimension);
  setData(root, "slice", applied.dimension);
  setData(root, "generation", String(applied.generation));
  setData(root, "usageKey", applied.query.queryKey);
  setData(root, "key", key);
  setData(root, "scope", scope);
  setData(root, "rowCount", String(applied.rows.length));
  setData(root, "empty", applied.empty ? "true" : "false");
  setData(root, "state", applied.empty ? "empty" : "ready");
  setData(root, "projectId", applied.query.projectId ?? first?.projectId ?? "");
  setData(
    root,
    "sessionId",
    applied.query.sessionId ?? first?.sessionId ?? "",
  );
  setData(
    root,
    "providerId",
    applied.query.providerId ?? first?.providerId ?? "",
  );
  setData(root, "period", applied.query.periodKey ?? first?.periodKey ?? "");
  setData(root, "cacheReadPct", percentValue(first?.cacheReadPct ?? null));
  setData(root, "totalTokens", first === null ? "" : String(first.totalTokens));
  setData(root, "eventCount", first === null ? "" : String(first.eventCount));

  const section = element(owner, "section", "usage-view token-view");
  section.tabIndex = 0;
  setData(section, "dimension", applied.dimension);
  setData(section, "generation", String(applied.generation));
  setData(section, "usageKey", applied.query.queryKey);
  setData(section, "empty", applied.empty ? "true" : "false");

  const title = element(owner, "h2", "usage-title");
  title.textContent = "Token usage";
  section.append(title);

  const dimensions = element(owner, "div", "usage-dimensions");
  for (const dimension of USAGE_DIMENSIONS) {
    const active = dimension === applied.dimension;
    const button = element(
      owner,
      "button",
      active ? "usage-dimension active" : "usage-dimension",
    );
    button.dataset.dimension = dimension;
    button.dataset.active = active ? "true" : "false";
    button.textContent = DIMENSION_LABELS[dimension];
    button.tabIndex = active ? 0 : -1;
    dimensions.append(button);
  }
  section.append(dimensions);

  const scopeLine = element(owner, "p", "usage-scope");
  scopeLine.dataset.scope = scope;
  scopeLine.dataset.dimension = applied.dimension;
  scopeLine.textContent = scope;
  section.append(scopeLine);

  if (applied.empty) {
    const empty = element(owner, "div", "usage-empty token-empty");
    empty.dataset.empty = "true";
    empty.dataset.state = "empty";
    empty.textContent = "No token usage for this scope.";
    section.append(empty);
  } else {
    const slices = element(owner, "div", "usage-slices");
    for (const row of applied.rows) {
      slices.append(renderSlice(owner, row, applied.dimension));
    }
    section.append(slices);
  }

  root.append(section);
}

function renderSlice(
  owner: Document,
  row: UsageSliceTotals,
  activeDimension: UsageDimension,
): HTMLElement {
  const dimension = row.dimension ?? activeDimension;
  const slice = element(owner, "section", "usage-slice token-slice");
  slice.tabIndex = 0;
  setData(slice, "slice", dimension);
  setData(slice, "dimension", dimension);
  setData(slice, "key", row.key);
  setData(slice, "label", row.label);
  setData(slice, "projectId", row.projectId ?? "");
  setData(slice, "sessionId", row.sessionId ?? "");
  setData(slice, "providerId", row.providerId ?? "");
  setData(slice, "period", row.periodKey ?? "");
  setData(slice, "eventCount", String(row.eventCount));
  setData(slice, "freshInputTokens", String(row.freshInputTokens));
  setData(slice, "cacheReadTokens", String(row.cacheReadTokens));
  setData(slice, "cacheWriteTokens", String(row.cacheWriteTokens));
  setData(slice, "outputTokens", String(row.outputTokens));
  setData(slice, "totalInputTokens", String(row.totalInputTokens));
  setData(slice, "totalTokens", String(row.totalTokens));
  setData(slice, "mcpCalls", String(row.mcpCalls));
  setData(slice, "mcpBytes", String(row.mcpBytes));
  setData(slice, "costUsdEst", costValue(row.costUsdEst));
  setData(slice, "cacheReadPct", percentValue(row.cacheReadPct));
  setData(slice, "empty", "false");

  const heading = element(owner, "h3", "usage-slice-title");
  heading.textContent = `${DIMENSION_LABELS[dimension]}: ${row.label}`;
  slice.append(heading);

  const share = element(owner, "div", "usage-cache-share");
  share.dataset.metric = "cache_read_pct";
  share.dataset.value = percentValue(row.cacheReadPct);
  share.textContent = `Cache read share: ${formatPercent(row.cacheReadPct)}`;
  slice.append(share);

  const metrics = element(owner, "div", "usage-metrics");
  for (const metric of metricEntries(row)) {
    const metricRow = element(owner, "div", "usage-metric");
    metricRow.dataset.metric = metric.key;
    metricRow.dataset.value = metric.raw;
    const label = element(owner, "span", "usage-metric-label");
    label.textContent = metric.label;
    const value = element(owner, "span", "usage-metric-value");
    value.dataset.metric = metric.key;
    value.dataset.value = metric.raw;
    value.textContent = metric.display;
    metricRow.append(label, value);
    metrics.append(metricRow);
  }
  slice.append(metrics);
  return slice;
}

function metricEntries(row: UsageSliceTotals): readonly {
  readonly key: string;
  readonly label: string;
  readonly raw: string;
  readonly display: string;
}[] {
  return [
    integerMetric("event_count", "Events", row.eventCount),
    integerMetric(
      "fresh_input_tokens",
      "Fresh input",
      row.freshInputTokens,
    ),
    integerMetric(
      "cache_read_tokens",
      "Cache read",
      row.cacheReadTokens,
    ),
    {
      key: "cache_read_pct",
      label: "Cache read share",
      raw: percentValue(row.cacheReadPct),
      display: formatPercent(row.cacheReadPct),
    },
    integerMetric(
      "cache_write_tokens",
      "Cache write",
      row.cacheWriteTokens,
    ),
    integerMetric("output_tokens", "Output", row.outputTokens),
    integerMetric(
      "total_input_tokens",
      "Total input",
      row.totalInputTokens,
    ),
    integerMetric("total_tokens", "Total tokens", row.totalTokens),
    integerMetric("mcp_calls", "MCP calls", row.mcpCalls),
    integerMetric("mcp_bytes", "MCP bytes", row.mcpBytes),
    {
      key: "cost_usd_est",
      label: "Estimated cost",
      raw: costValue(row.costUsdEst),
      display: formatCost(row.costUsdEst),
    },
  ];
}

function integerMetric(
  key: string,
  label: string,
  value: number,
): { readonly key: string; readonly label: string; readonly raw: string; readonly display: string } {
  return {
    key,
    label,
    raw: String(value),
    display: String(value),
  };
}

function scopeText(
  query: UsageQueryToken,
  rows: readonly UsageSliceTotals[],
  dimension: UsageDimension,
): string {
  const parts: string[] = [];
  const projects = distinctValues(
    query.projectId ?? null,
    rows.map((row) => row.projectId),
  );
  const sessions = distinctValues(
    query.sessionId ?? null,
    rows.map((row) => row.sessionId),
  );
  const providers = distinctValues(
    query.providerId ?? null,
    rows.map((row) => row.providerId),
  );
  const periods = distinctValues(
    query.periodKey ?? null,
    rows.map((row) => row.periodKey),
  );
  const describe = (
    label: string,
    values: readonly string[],
  ): string | null => {
    if (values.length === 0) {
      return null;
    }
    if (values.length === 1) {
      return `${label} ${values[0]}`;
    }
    return `${label} all (${values.length})`;
  };
  const projectText = describe("Project", projects);
  const sessionText = describe("Session", sessions);
  const providerText = describe("Provider", providers);
  const periodText = describe("Period", periods);
  for (const part of [
    projectText,
    sessionText,
    providerText,
    periodText,
  ]) {
    if (part !== null) {
      parts.push(part);
    }
  }
  parts.push(`Slice ${DIMENSION_LABELS[dimension]}`);
  return parts.join(" · ");
}

function distinctValues(
  queryValue: string | null,
  values: readonly (string | null)[],
): readonly string[] {
  const found: string[] = [];
  if (queryValue !== null) {
    found.push(queryValue);
  }
  for (const value of values) {
    if (value !== null && !found.includes(value)) {
      found.push(value);
    }
  }
  return found;
}

function findCollection(
  record: RawRecord,
  dimension: UsageDimension | null,
): { readonly dimension: UsageDimension; readonly value: unknown } | null {
  const dimensions =
    dimension === null ? DIMENSION_ORDER : [dimension];
  for (const candidate of dimensions) {
    for (const name of COLLECTION_FIELDS[candidate]) {
      if (!Object.prototype.hasOwnProperty.call(record, name)) {
        continue;
      }
      const value = record[name];
      if (value !== undefined) {
        return { dimension: candidate, value };
      }
    }
  }
  return null;
}

function isPlainUsageMap(record: RawRecord): boolean {
  const entries = Object.entries(record);
  if (entries.length === 0) {
    return false;
  }
  return entries.every(([, value]) => {
    if (Array.isArray(value)) {
      return value.every((entry) => isRecord(entry));
    }
    return isRecord(value);
  });
}

function hasAnyCounter(record: RawRecord): boolean {
  return (
    hasField(record, EVENT_FIELDS) ||
    hasField(record, FRESH_INPUT_FIELDS) ||
    hasField(record, CACHE_READ_FIELDS) ||
    hasField(record, CACHE_WRITE_FIELDS) ||
    hasField(record, OUTPUT_FIELDS) ||
    hasField(record, MCP_CALL_FIELDS) ||
    hasField(record, MCP_BYTE_FIELDS) ||
    hasField(record, COST_FIELDS) ||
    hasField(record, TOTAL_INPUT_FIELDS) ||
    hasField(record, TOTAL_TOKEN_FIELDS) ||
    hasField(record, CACHE_PCT_FIELDS)
  );
}

function hasNestedCounters(record: RawRecord): boolean {
  for (const name of NESTED_COUNTER_FIELDS) {
    const nested = asRecord(record[name]);
    if (nested !== null && hasAnyCounter(nested)) {
      return true;
    }
  }
  return false;
}

function isStaleRow(row: NormalizedRow): boolean {
  return row.stale;
}

function inferDimensionFromRows(
  rows: readonly NormalizedRow[],
): UsageDimension | null {
  for (const dimension of DIMENSION_ORDER) {
    for (const row of rows) {
      if (
        dimensionValue(dimension, {
          projectId: row.projectId,
          sessionId: row.sessionId,
          providerId: row.providerId,
          periodKey: row.periodKey,
        }) !== null
      ) {
        return dimension;
      }
    }
  }
  return null;
}

function inferDimensionFromRecord(
  record: RawRecord,
): UsageDimension | null {
  for (const dimension of DIMENSION_ORDER) {
    if (
      dimensionValue(dimension, {
        projectId: firstText(record, PROJECT_FIELDS),
        sessionId: firstText(record, SESSION_FIELDS),
        providerId: firstText(record, PROVIDER_FIELDS),
        periodKey: periodKeyOf(record),
      }) !== null
    ) {
      return dimension;
    }
  }
  return null;
}

function detectInputDimension(input: UsageInput): UsageDimension | null {
  if (input === null || input === undefined) {
    return null;
  }
  if (Array.isArray(input)) {
    for (const entry of input) {
      const record = asRecord(entry);
      if (record === null) {
        continue;
      }
      const explicit = dimensionFromRecord(record);
      if (explicit !== null) {
        return explicit;
      }
      const inferred = inferDimensionFromRecord(record);
      if (inferred !== null) {
        return inferred;
      }
    }
    return null;
  }
  const record = asRecord(input);
  if (record === null) {
    return null;
  }
  const explicit = dimensionFromRecord(record);
  if (explicit !== null) {
    return explicit;
  }
  for (const dimension of DIMENSION_ORDER) {
    for (const name of COLLECTION_FIELDS[dimension]) {
      if (record[name] !== undefined) {
        return dimension;
      }
    }
  }
  if (isPlainUsageMap(record)) {
    return "provider";
  }
  return inferDimensionFromRecord(record);
}

function dimensionFromRecord(
  record: RawRecord,
): UsageDimension | null {
  const raw = fieldValue(record, DIMENSION_FIELDS);
  if (raw === undefined || raw === null) {
    return null;
  }
  return normalizeDimension(raw);
}

function dimensionValue(
  dimension: UsageDimension | null,
  values: {
    readonly projectId: string | null;
    readonly sessionId: string | null;
    readonly providerId: string | null;
    readonly periodKey: string | null;
  },
): string | null {
  if (dimension === "project") {
    return values.projectId;
  }
  if (dimension === "session") {
    return values.sessionId;
  }
  if (dimension === "provider") {
    return values.providerId;
  }
  if (dimension === "period") {
    return values.periodKey;
  }
  return null;
}

function normalizeDimension(value: unknown): UsageDimension | null {
  const text = textOf(value);
  if (text === null) {
    return null;
  }
  const key = text
    .trim()
    .toLowerCase()
    .replace(/^by[_ -]+/, "")
    .replace(/[\s-]+/g, "_");
  if (
    key === "project" ||
    key === "projects" ||
    key === "workspace" ||
    key === "repo"
  ) {
    return "project";
  }
  if (
    key === "session" ||
    key === "sessions" ||
    key === "conversation"
  ) {
    return "session";
  }
  if (
    key === "provider" ||
    key === "providers" ||
    key === "agent" ||
    key === "agents" ||
    key === "agent_kind" ||
    key === "model"
  ) {
    return "provider";
  }
  if (
    key === "period" ||
    key === "time" ||
    key === "window" ||
    key === "day" ||
    key === "week" ||
    key === "month" ||
    key === "date" ||
    key === "bucket"
  ) {
    return "period";
  }
  return null;
}

function periodKeyOf(record: RawRecord | null): string | null {
  if (record === null) {
    return null;
  }
  for (const name of PERIOD_FIELDS) {
    const raw = record[name];
    if (raw === undefined || raw === null) {
      continue;
    }
    const direct = textOf(raw);
    if (direct !== null) {
      return direct;
    }
    const nested = asRecord(raw);
    if (nested !== null) {
      const key = firstText(nested, [
        "periodKey",
        "period_key",
        "key",
        "id",
        "label",
        "name",
        "kind",
        "windowKind",
        "window_kind",
        "bucket",
      ]);
      if (key !== null) {
        return key;
      }
      const start = numericField(nested, [
        "startEpochMs",
        "start_epoch_ms",
        "start",
        "from",
      ], { integer: true }).value;
      const end = numericField(nested, [
        "endEpochMs",
        "end_epoch_ms",
        "end",
        "to",
        "until",
      ], { integer: true }).value;
      if (start !== null || end !== null) {
        return `${start ?? ""}..${end ?? ""}`;
      }
    }
  }
  const start = numericField(record, [
    "startEpochMs",
    "start_epoch_ms",
    "fromEpochMs",
    "from_epoch_ms",
  ], { integer: true }).value;
  const end = numericField(record, [
    "endEpochMs",
    "end_epoch_ms",
    "toEpochMs",
    "to_epoch_ms",
  ], { integer: true }).value;
  if (start !== null || end !== null) {
    return `${start ?? ""}..${end ?? ""}`;
  }
  return null;
}

function rangeFieldsValid(record: RawRecord): boolean {
  const start = numericField(record, [
    "startEpochMs",
    "start_epoch_ms",
    "fromEpochMs",
    "from_epoch_ms",
  ], { integer: true });
  const end = numericField(record, [
    "endEpochMs",
    "end_epoch_ms",
    "toEpochMs",
    "to_epoch_ms",
  ], { integer: true });
  return start.valid && end.valid;
}

function buildQueryKey(
  query: Omit<NormalizedQuery, "queryKey">,
): string {
  return JSON.stringify([
    query.dimension,
    query.projectId,
    query.sessionId,
    query.providerId,
    query.periodKey,
    query.requestId,
  ]);
}

function tokenOf(query: NormalizedQuery): UsageQueryToken {
  return {
    ...(query.dimension === null ? {} : { dimension: query.dimension }),
    ...(query.projectId === null ? {} : { projectId: query.projectId }),
    ...(query.sessionId === null ? {} : { sessionId: query.sessionId }),
    ...(query.providerId === null ? {} : { providerId: query.providerId }),
    ...(query.periodKey === null ? {} : { periodKey: query.periodKey }),
    ...(query.requestId === null ? {} : { requestId: query.requestId }),
    generation: query.generation ?? 0,
    queryKey: query.queryKey,
  };
}

function looksLikeQuery(value: unknown): boolean {
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  if (hasAnyCounter(record) || hasNestedCounters(record)) {
    return false;
  }
  for (const dimension of USAGE_DIMENSIONS) {
    for (const name of COLLECTION_FIELDS[dimension]) {
      if (record[name] !== undefined) {
        return false;
      }
    }
  }
  return (
    hasField(record, DIMENSION_FIELDS) ||
    hasField(record, PROJECT_FIELDS) ||
    hasField(record, SESSION_FIELDS) ||
    hasField(record, PROVIDER_FIELDS) ||
    hasField(record, PERIOD_FIELDS) ||
    hasField(record, GENERATION_FIELDS) ||
    hasField(record, REQUEST_FIELDS) ||
    Object.keys(record).length === 0
  );
}

function looksLikeUsageInput(value: unknown): boolean {
  if (Array.isArray(value)) {
    return true;
  }
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  if (hasAnyCounter(record) || hasNestedCounters(record)) {
    return true;
  }
  for (const dimension of USAGE_DIMENSIONS) {
    for (const name of COLLECTION_FIELDS[dimension]) {
      if (record[name] !== undefined) {
        return true;
      }
    }
  }
  return isPlainUsageMap(record);
}

function numericField(
  record: RawRecord,
  names: readonly string[],
  options: NumericOptions = {},
): NumericRead {
  const raw = fieldValue(record, names);
  if (raw === undefined) {
    return { present: false, value: null, valid: true };
  }
  if (raw === null) {
    return { present: true, value: null, valid: true };
  }
  let parsed: number;
  if (typeof raw === "number") {
    parsed = raw;
  } else if (typeof raw === "string" && raw.trim().length > 0) {
    const trimmed = raw.trim();
    parsed = Number(
      trimmed.endsWith("%") ? trimmed.slice(0, -1).trim() : trimmed,
    );
  } else {
    return { present: true, value: null, valid: false };
  }
  if (!Number.isFinite(parsed) || parsed < 0) {
    return { present: true, value: null, valid: false };
  }
  if (options.integer === true && !Number.isSafeInteger(parsed)) {
    return { present: true, value: null, valid: false };
  }
  return { present: true, value: parsed, valid: true };
}

function fieldValue(
  record: RawRecord,
  names: readonly string[],
): unknown {
  for (const name of names) {
    if (Object.prototype.hasOwnProperty.call(record, name)) {
      return record[name];
    }
  }
  return undefined;
}

function hasField(record: RawRecord, names: readonly string[]): boolean {
  return names.some((name) =>
    Object.prototype.hasOwnProperty.call(record, name),
  );
}

function firstText(
  record: RawRecord | null,
  names: readonly string[],
): string | null {
  if (record === null) {
    return null;
  }
  for (const name of names) {
    const field = record[name];
    if (typeof field === "string" && field.trim().length > 0) {
      return field;
    }
  }
  return null;
}

function firstTextFrom(
  records: readonly (RawRecord | null)[],
  names: readonly string[],
): string | null {
  for (const record of records) {
    const found = firstText(record, names);
    if (found !== null) {
      return found;
    }
  }
  return null;
}

function textOf(value: unknown): string | null {
  if (typeof value === "string" && value.trim().length > 0) {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  return null;
}

function normalizedWord(value: unknown): string | null {
  return typeof value === "string"
    ? value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_")
    : null;
}

function isUnconfirmedStatus(value: unknown): boolean {
  const word = normalizedWord(value);
  return (
    word === "stale" ||
    word === "outdated" ||
    word === "pending" ||
    word === "unconfirmed"
  );
}

function percentValue(value: number | null): string {
  return value === null ? "" : String(value);
}

function costValue(value: number | null): string {
  return value === null ? "" : String(value);
}

function formatPercent(value: number | null): string {
  return value === null ? "—" : `${String(value)}%`;
}

function formatCost(value: number | null): string {
  return value === null ? "—" : `$${String(value)}`;
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

function safeGeneration(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 0;
}

function isRecord(value: unknown): value is RawRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asRecord(value: unknown): RawRecord | null {
  return isRecord(value) ? value : null;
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

function requireRoot(value: HTMLElement | null | undefined): HTMLElement {
  if (
    value === null ||
    value === undefined ||
    typeof value.replaceChildren !== "function" ||
    typeof value.ownerDocument !== "object"
  ) {
    throw new TypeError("Usage view requires a DOM root element");
  }
  return value;
}

function defaultUsageRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new ReferenceError(
      "renderUsage needs a root element when no document exists",
    );
  }
  const found = document.querySelector<HTMLElement>(
    "#tokens, [data-tokens], #token, [data-token], #usage, [data-usage]",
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
  throw new ReferenceError("No Token usage host element was found");
}
