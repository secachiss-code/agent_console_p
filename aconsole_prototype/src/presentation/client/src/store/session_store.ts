import type {
  EventDelta,
  SessionSnapshot,
  SnapshotEnvelope,
} from "../contracts/snapshot";

export interface SessionRow {
  readonly sessionId: string;
  readonly title: string;
  readonly projectId?: string;
  readonly status?: string;
  readonly writerTabId?: string | null;
  /** AConsole itself works here, through the sites of the browser. */
  readonly web?: boolean;
}

/** A server row enriched with the project that owns it. */
export interface SessionRecord extends SessionRow {
  readonly projectId: string;
  readonly status: string;
  readonly writerTabId: string | null;
}

/** The last server revision accepted for one project. */
export interface EventCursor {
  readonly epoch: string;
  readonly seq: number;
}

export type ApplyStatus =
  | "snapshot-applied"
  | "delta-applied"
  | "stale-snapshot"
  | "retired-snapshot"
  | "stale-delta"
  | "duplicate-delta"
  | "epoch-mismatch"
  | "gap"
  | "snapshot-required"
  | "project-mismatch"
  | "invalid";

/**
 * The result of one server revision. `cursor` always describes the revision
 * that remains authoritative, so a rejected delta can be retried from it.
 */
export interface ApplyOutcome {
  readonly accepted: boolean;
  readonly status: ApplyStatus;
  readonly projectId: string | null;
  readonly cursor: EventCursor | null;
  /** True when the caller needs the W05 snapshot/catchup recovery path. */
  readonly requiresResync: boolean;
}

/** Called after one confirmed change to server rows or the active selection. */
export type SessionStoreListener = () => void;

const MAX_RETIRED_EPOCHS = 16;

const SESSION_STATE_EVENTS = new Set([
  "session.created",
  "session.updated",
  "session.renamed",
  "session.restored",
  "session.archived",
  "session.deleted",
  "session.removed",
]);

/**
 * Server-backed app state with local viewport data kept beside it.
 *
 * A snapshot is the only way to enter a new epoch. Deltas are accepted only at
 * `last seq + 1`; an old or duplicate delta changes nothing, while a gap asks
 * W05 to repair the cursor. Active selection and drafts live in local maps, so
 * replacing the server rows never discards them.
 */
export class SessionStore {
  private readonly sessionsByProject = new Map<
    string,
    Map<string, SessionRecord>
  >();

  private readonly watermarks = new Map<string, EventCursor>();

  private readonly retiredEpochs = new Map<string, Set<string>>();

  /** Drafts are keyed by project first, then by the stable session id. */
  private readonly drafts = new Map<string, Map<string, string>>();

  private readonly listeners = new Set<SessionStoreListener>();

  private currentProjectIdValue: string | null = null;

  private activeSessionIdValue: string | null = null;

  /**
   * Observe confirmed row and selection changes.
   *
   * The listener is deliberately synchronous and receives no payload: views
   * read `list`, `activeProjectId`, and `activeSessionId` after one revision.
   * An exception in one listener cannot break the store or another listener.
   */
  subscribe(listener: SessionStoreListener): () => void {
    if (typeof listener !== "function") {
      throw new TypeError("listener must be a function");
    }
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  get activeProjectId(): string | null {
    return this.currentProjectIdValue;
  }

  get activeSessionId(): string | null {
    return this.activeSessionIdValue;
  }

  get activeSession(): SessionRecord | null {
    if (
      this.currentProjectIdValue === null ||
      this.activeSessionIdValue === null
    ) {
      return null;
    }
    return (
      this.sessionsByProject
        .get(this.currentProjectIdValue)
        ?.get(this.activeSessionIdValue) ?? null
    );
  }

  /** Select an empty or not-yet-loaded project without changing drafts. */
  selectProject(projectId: string): void {
    if (!isText(projectId)) {
      throw new TypeError("projectId must be a non-empty string");
    }
    this.switchProject(projectId);
    this.notify();
  }

  /** Select the workspace the viewport belongs to. */
  selectSession(projectId: string, sessionId: string): void {
    if (!isText(projectId) || !isText(sessionId)) {
      throw new TypeError("projectId and sessionId must be non-empty strings");
    }
    this.switchProject(projectId);
    this.activeSessionIdValue = sessionId;
    this.notify();
  }

  clearActiveSession(): void {
    if (this.activeSessionIdValue === null) {
      return;
    }
    this.activeSessionIdValue = null;
    this.notify();
  }

  /** The accepted server revision for a project, or the active project. */
  cursor(
    projectId: string | null = this.currentProjectIdValue,
  ): EventCursor | null {
    if (projectId === null) {
      return null;
    }
    return copyCursor(this.watermarks.get(projectId));
  }

  /**
   * Replace the server rows for one project from an authoritative snapshot.
   *
   * A non-empty snapshot names its project through its session rows. Select
   * the project first when the stream is currently empty.
   */
  applySnapshot(envelope: SnapshotEnvelope): ApplyOutcome {
    const snapshot = envelope.snapshot;
    const epoch = envelope.epoch;
    const seq = snapshot.seq;
    if (
      !isText(epoch) ||
      !Number.isSafeInteger(seq) ||
      seq < 0 ||
      !Array.isArray(snapshot.sessions)
    ) {
      return this.rejected("invalid", this.currentProjectIdValue, null);
    }

    const rows = new Map<string, SessionRecord>();
    let inferredProjectId: string | null = null;
    for (const session of snapshot.sessions) {
      if (!validSession(session)) {
        return this.rejected("invalid", this.currentProjectIdValue, null);
      }
      if (inferredProjectId === null) {
        inferredProjectId = session.project_id;
      } else if (inferredProjectId !== session.project_id) {
        return this.rejected(
          "project-mismatch",
          this.currentProjectIdValue,
          this.cursor(this.currentProjectIdValue),
        );
      }
      rows.set(session.session_id, sessionRow(session));
    }

    const scope = inferredProjectId ?? this.currentProjectIdValue;
    if (scope === null || !isText(scope)) {
      return this.rejected("invalid", null, null);
    }

    const previous = this.watermarks.get(scope);
    if (this.retiredEpochs.get(scope)?.has(epoch) === true) {
      return this.rejected("retired-snapshot", scope, previous);
    }
    if (
      previous !== undefined &&
      previous.epoch === epoch &&
      seq <= previous.seq
    ) {
      return this.rejected("stale-snapshot", scope, previous);
    }
    if (previous !== undefined && previous.epoch !== epoch) {
      this.retireEpoch(scope, previous.epoch);
    }

    this.sessionsByProject.set(scope, rows);
    this.watermarks.set(scope, { epoch, seq });
    this.switchProject(scope);
    if (
      this.activeSessionIdValue !== null &&
      !rows.has(this.activeSessionIdValue)
    ) {
      this.activeSessionIdValue = null;
    }

    this.notify();
    return this.accepted("snapshot-applied", scope, { epoch, seq });
  }

  /**
   * Apply one ordered event. The event body may carry `project_id` and `epoch`;
   * when present they bind the delta to the same stream as the snapshot.
   */
  applyDelta(delta: EventDelta): ApplyOutcome {
    const seq = delta.seq;
    if (
      !Number.isSafeInteger(seq) ||
      seq < 0 ||
      !isText(delta.event_type) ||
      typeof delta.body_json !== "string"
    ) {
      return this.rejected("invalid", this.currentProjectIdValue, null);
    }

    const body = parseBody(delta.body_json);
    const bodyProjectId = body === null ? undefined : textField(body, [
      "project_id",
      "projectId",
    ]);
    let scope = this.currentProjectIdValue;
    if (bodyProjectId !== undefined) {
      if (scope !== null && scope !== bodyProjectId) {
        return this.rejected(
          "project-mismatch",
          scope,
          this.cursor(scope),
        );
      }
      scope = bodyProjectId;
    }
    if (scope === null) {
      return this.rejected("snapshot-required", null, null, true);
    }

    const previous = this.watermarks.get(scope);
    if (previous === undefined) {
      return this.rejected("snapshot-required", scope, null, true);
    }
    const bodyEpoch = body === null ? undefined : textField(body, ["epoch"]);
    if (bodyEpoch !== undefined && bodyEpoch !== previous.epoch) {
      return this.rejected("epoch-mismatch", scope, previous, true);
    }
    if (seq <= previous.seq) {
      return this.rejected(
        seq === previous.seq ? "duplicate-delta" : "stale-delta",
        scope,
        previous,
      );
    }
    if (seq !== previous.seq + 1) {
      return this.rejected("gap", scope, previous, true);
    }

    if (SESSION_STATE_EVENTS.has(delta.event_type)) {
      this.applySessionEvent(scope, delta.event_type, body);
    }
    const cursor = { epoch: previous.epoch, seq };
    this.watermarks.set(scope, cursor);
    this.switchProject(scope);
    const rows = this.sessionsByProject.get(scope);
    if (
      this.activeSessionIdValue !== null &&
      rows?.has(this.activeSessionIdValue) !== true
    ) {
      this.activeSessionIdValue = null;
    }

    this.notify();
    return this.accepted("delta-applied", scope, cursor);
  }

  /** Rows of the active project, or of an explicitly named project. */
  list(
    projectId: string | null = this.currentProjectIdValue,
  ): readonly SessionRecord[] {
    if (projectId === null) {
      return [];
    }
    const rows = this.sessionsByProject.get(projectId);
    return rows === undefined ? [] : Array.from(rows.values());
  }

  /**
   * Apply one confirmed writer owner to an already loaded row.
   *
   * This is the O(1) path for an RPC that returns the committed writer state
   * (for example `session.handoff`). It does not move the snapshot watermark
   * or touch drafts; the next authoritative snapshot remains free to confirm
   * the same owner again.
   */
  applyWriter(
    projectId: string,
    sessionId: string,
    writerTabId: string | null,
    status?: string,
  ): boolean {
    if (!isText(projectId) || !isText(sessionId)) {
      throw new TypeError("projectId and sessionId must be non-empty strings");
    }
    const rows = this.sessionsByProject.get(projectId);
    const existing = rows?.get(sessionId);
    if (rows === undefined || existing === undefined) {
      return false;
    }
    rows.set(sessionId, {
      ...existing,
      writerTabId,
      status: status ?? existing.status,
    });
    this.notify();
    return true;
  }

  /**
   * Keep the basic store API for local fixtures. Server snapshots should use
   * `applySnapshot`, because only that method updates the watermark.
   */
  replace(rows: readonly SessionRow[]): void {
    if (rows.length === 0) {
      if (this.currentProjectIdValue !== null) {
        this.sessionsByProject.set(this.currentProjectIdValue, new Map());
      }
      this.activeSessionIdValue = null;
      this.notify();
      return;
    }
    const declared = rows.find((row) => row.projectId !== undefined)?.projectId;
    const scope = declared ?? this.currentProjectIdValue ?? "";
    const next = new Map<string, SessionRecord>();
    for (const row of rows) {
      if (row.projectId !== undefined && row.projectId !== scope) {
        throw new Error("replace cannot mix sessions from different projects");
      }
      next.set(row.sessionId, {
        sessionId: row.sessionId,
        projectId: scope,
        title: row.title,
        status: row.status ?? "active",
        writerTabId: row.writerTabId ?? null,
      });
    }
    this.sessionsByProject.set(scope, next);
    this.switchProject(scope);
    if (
      this.activeSessionIdValue !== null &&
      !next.has(this.activeSessionIdValue)
    ) {
      this.activeSessionIdValue = null;
    }
    this.notify();
  }

  setDraft(projectId: string, sessionId: string, text: string): void {
    if (!isText(projectId) || !isText(sessionId)) {
      throw new TypeError("projectId and sessionId must be non-empty strings");
    }
    let bySession = this.drafts.get(projectId);
    if (bySession === undefined) {
      bySession = new Map<string, string>();
      this.drafts.set(projectId, bySession);
    }
    bySession.set(sessionId, text);
  }

  /** The draft for a stable workspace key; an absent draft is empty text. */
  getDraft(projectId: string, sessionId: string): string {
    return this.drafts.get(projectId)?.get(sessionId) ?? "";
  }

  clearDraft(projectId: string, sessionId: string): void {
    const bySession = this.drafts.get(projectId);
    if (bySession === undefined) {
      return;
    }
    bySession.delete(sessionId);
    if (bySession.size === 0) {
      this.drafts.delete(projectId);
    }
  }

  private applySessionEvent(
    projectId: string,
    eventType: string,
    body: Readonly<Record<string, unknown>> | null,
  ): void {
    if (body === null) {
      return;
    }
    const data = eventData(body);
    const sessionId = textField(data, ["session_id", "sessionId"]);
    if (sessionId === undefined) {
      return;
    }
    const rows = this.sessionsByProject.get(projectId);
    if (rows === undefined) {
      return;
    }
    const existing = rows.get(sessionId);

    if (eventType === "session.deleted" || eventType === "session.removed") {
      rows.delete(sessionId);
      return;
    }
    if (eventType === "session.archived") {
      if (existing === undefined) {
        return;
      }
      rows.set(sessionId, {
        ...existing,
        status: textField(data, ["status"]) ?? "archived",
      });
      return;
    }

    const title = textField(data, ["title"]) ?? existing?.title ?? sessionId;
    const status =
      textField(data, ["status"]) ??
      (eventType === "session.restored"
        ? "active"
        : existing?.status ?? "active");
    const writerTabId = nullableTextField(data, [
      "writer_tab_id",
      "writerTabId",
    ]);
    rows.set(sessionId, {
      sessionId,
      projectId,
      title,
      status,
      writerTabId:
        writerTabId === undefined
          ? existing?.writerTabId ?? null
          : writerTabId,
      ...((data["web"] ?? existing?.web) === true ? { web: true } : {}),
    });
  }

  private switchProject(projectId: string): void {
    if (this.currentProjectIdValue === projectId) {
      return;
    }
    this.currentProjectIdValue = projectId;
    this.activeSessionIdValue = null;
  }

  private notify(): void {
    for (const listener of Array.from(this.listeners)) {
      try {
        listener();
      } catch {
        // A broken view must not roll back an already confirmed revision.
      }
    }
  }

  private retireEpoch(projectId: string, epoch: string): void {
    let retired = this.retiredEpochs.get(projectId);
    if (retired === undefined) {
      retired = new Set<string>();
      this.retiredEpochs.set(projectId, retired);
    }
    retired.add(epoch);
    while (retired.size > MAX_RETIRED_EPOCHS) {
      const oldest = retired.values().next().value;
      if (oldest === undefined) {
        break;
      }
      retired.delete(oldest);
    }
  }

  private accepted(
    status: "snapshot-applied" | "delta-applied",
    projectId: string,
    cursor: EventCursor,
  ): ApplyOutcome {
    return {
      accepted: true,
      status,
      projectId,
      cursor: copyCursor(cursor),
      requiresResync: false,
    };
  }

  private rejected(
    status: Exclude<ApplyStatus, "snapshot-applied" | "delta-applied">,
    projectId: string | null,
    cursor: EventCursor | null | undefined,
    requiresResync = false,
  ): ApplyOutcome {
    return {
      accepted: false,
      status,
      projectId,
      cursor: copyCursor(cursor ?? undefined),
      requiresResync,
    };
  }
}

function validSession(session: SessionSnapshot): boolean {
  return isText(session.session_id) && isText(session.project_id);
}

function sessionRow(session: SessionSnapshot): SessionRecord {
  return {
    sessionId: session.session_id,
    projectId: session.project_id,
    title: textField(session, ["title"]) ?? session.session_id,
    status: textField(session, ["status"]) ?? "active",
    writerTabId:
      nullableTextField(session, ["writer_tab_id", "writerTabId"]) ?? null,
    ...(session.web === true ? { web: true } : {}),
  };
}

function parseBody(bodyJson: string): Readonly<Record<string, unknown>> | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(bodyJson);
  } catch {
    return null;
  }
  return isRecord(parsed) ? parsed : null;
}

function eventData(
  body: Readonly<Record<string, unknown>>,
): Readonly<Record<string, unknown>> {
  const session = body["session"];
  return isRecord(session) ? { ...session, ...body } : body;
}

function textField(
  value: Readonly<Record<string, unknown>> | SessionSnapshot,
  names: readonly string[],
): string | undefined {
  const record = value as Readonly<Record<string, unknown>>;
  for (const name of names) {
    const field = record[name];
    if (typeof field === "string" && field.length > 0) {
      return field;
    }
  }
  return undefined;
}

function nullableTextField(
  value: Readonly<Record<string, unknown>> | SessionSnapshot,
  names: readonly string[],
): string | null | undefined {
  const record = value as Readonly<Record<string, unknown>>;
  for (const name of names) {
    if (!(name in record)) {
      continue;
    }
    const field = record[name];
    if (field === null) {
      return null;
    }
    if (typeof field === "string") {
      return field;
    }
  }
  return undefined;
}

function copyCursor(cursor: EventCursor | undefined): EventCursor | null {
  return cursor === undefined ? null : { epoch: cursor.epoch, seq: cursor.seq };
}

function isRecord(
  value: unknown,
): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}
