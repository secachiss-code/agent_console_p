import type { HandoffParams } from "../contracts/command";
import type { SessionSnapshot, SnapshotEnvelope } from "../contracts/snapshot";
import type { SessionStore } from "../store/session_store";

/** Canonical AIP-193 code of a worktree whose writer belongs to another tab. */
export const WORKTREE_BUSY_CODE = 2001;

/** The smallest W03 surface this presenter needs. */
export interface HandoffRpc {
  request(
    method: "session.handoff",
    params: HandoffParams,
  ): Promise<unknown>;
}

export interface SessionPresenterDependencies {
  readonly rpc: HandoffRpc;
  readonly store: SessionStore;
}

/** A refusal rendered by the busy card next to the handoff action. */
export interface HandoffDiagnostic {
  readonly code: number | string | null;
  readonly message: string;
  readonly hint: string | null;
  readonly retryable: boolean;
  readonly sessionId: string | null;
  readonly ownerTabId: string | null;
  readonly targetTabId: string | null;
}

/** A parsed structured WORKTREE_BUSY response. */
export interface WorktreeBusy {
  readonly sessionId: string | null;
  readonly ownerTabId: string | null;
  readonly targetTabIds: readonly string[];
  readonly diagnostic: HandoffDiagnostic;
}

/** The owner committed by a successful ``session.handoff``. */
export interface ConfirmedWriterState {
  readonly sessionId: string;
  readonly projectId: string | null;
  readonly writerTabId: string | null;
  readonly status: string | null;
}

interface Selection {
  readonly projectId: string | null;
  readonly sessionId: string | null;
}

interface ParseContext {
  readonly sessionId?: string;
  readonly targetTabId?: string;
}

/**
 * Drive the handoff action of the busy card.
 *
 * One gesture owns one ``session.handoff`` request. A repeated click for the
 * same session joins the pending promise, so it cannot mint a second request.
 * The response is applied to the store only while the same project/session is
 * still selected; a late answer for another selection is ignored. A refusal
 * leaves the confirmed owner in place and exposes a diagnostic for the card.
 */
export class SessionPresenter {
  private readonly rpc: HandoffRpc;

  private readonly store: SessionStore;

  private readonly handoffs = new Map<string, Promise<void>>();

  private diagnosticValue: HandoffDiagnostic | null = null;

  private errorValue: unknown = null;

  private busyValue: WorktreeBusy | null = null;

  constructor(rpc: HandoffRpc, store: SessionStore);
  constructor(dependencies: SessionPresenterDependencies);
  constructor(
    rpcOrDependencies: HandoffRpc | SessionPresenterDependencies,
    store?: SessionStore,
  ) {
    if (isHandoffRpc(rpcOrDependencies)) {
      if (store === undefined) {
        throw new TypeError("SessionPresenter requires a SessionStore");
      }
      this.rpc = rpcOrDependencies;
      this.store = store;
      return;
    }
    this.rpc = rpcOrDependencies.rpc;
    this.store = rpcOrDependencies.store;
  }

  /** True while at least one handoff gesture waits for its response. */
  get pending(): boolean {
    return this.handoffs.size > 0;
  }

  get pendingCount(): number {
    return this.handoffs.size;
  }

  /** The last refusal in the form the busy card renders, or null. */
  get diagnostic(): HandoffDiagnostic | null {
    return this.diagnosticValue;
  }

  get diagnosticMessage(): string | null {
    return this.diagnosticValue?.message ?? null;
  }

  get lastDiagnostic(): HandoffDiagnostic | null {
    return this.diagnosticValue;
  }

  get lastError(): unknown {
    return this.errorValue;
  }

  /** Parsed WORKTREE_BUSY of the last refusal, when it was one. */
  get busy(): WorktreeBusy | null {
    return this.busyValue;
  }

  get worktreeBusy(): WorktreeBusy | null {
    return this.busyValue;
  }

  isPending(sessionId?: string): boolean {
    if (sessionId === undefined) {
      return this.pending;
    }
    return this.handoffs.has(sessionId);
  }

  clearDiagnostic(): void {
    this.diagnosticValue = null;
    this.errorValue = null;
    this.busyValue = null;
  }

  /**
   * Transfer ``sessionId`` to ``targetTabId``.
   *
   * The method resolves after a handled refusal so the busy card can keep its
   * confirmed owner and render the diagnostic. Invalid identifiers are a
   * programming error and reject before any RPC is sent.
   */
  handoff(sessionId: string, targetTabId: string): Promise<void> {
    const safeSessionId = requiredId(sessionId, "sessionId");
    const safeTargetTabId = requiredId(targetTabId, "targetTabId");
    const pending = this.handoffs.get(safeSessionId);
    if (pending !== undefined) {
      return pending;
    }

    const selection = this.selection();
    this.clearDiagnostic();
    const task = this.sendHandoff(
      safeSessionId,
      safeTargetTabId,
      selection,
    );
    this.handoffs.set(safeSessionId, task);
    void task.finally(() => {
      if (this.handoffs.get(safeSessionId) === task) {
        this.handoffs.delete(safeSessionId);
      }
    });
    return task;
  }

  /**
   * Start the handoff from a structured WORKTREE_BUSY card.
   *
   * The busy payload supplies the session id; the user-selected target tab is
   * validated before the single RPC is sent.
   */
  handoffFromBusy(busyError: unknown, targetTabId: string): Promise<void> {
    const busy = parseWorktreeBusy(busyError);
    if (busy === null || busy.sessionId === null) {
      throw new TypeError(
        "WORKTREE_BUSY must name the session that owns the worktree",
      );
    }
    return this.handoff(busy.sessionId, targetTabId);
  }

  private async sendHandoff(
    sessionId: string,
    targetTabId: string,
    selection: Selection,
  ): Promise<void> {
    try {
      const result = await this.rpc.request("session.handoff", {
        session_id: sessionId,
        tab_id: targetTabId,
      });
      this.applyConfirmedState(result, sessionId, selection);
      this.clearDiagnostic();
    } catch (error) {
      this.errorValue = error;
      this.diagnosticValue = diagnosticFrom(
        error,
        sessionId,
        targetTabId,
      );
      this.busyValue = parseWorktreeBusy(error, {
        sessionId,
        targetTabId,
      });
    }
  }

  private applyConfirmedState(
    result: unknown,
    sessionId: string,
    requested: Selection,
  ): void {
    const current = this.selection();
    if (
      requested.sessionId !== sessionId ||
      current.sessionId !== requested.sessionId ||
      current.projectId !== requested.projectId
    ) {
      return;
    }

    const confirmed = unwrapRpcResult(result);
    const snapshot = asSnapshotEnvelope(confirmed);
    if (snapshot !== null) {
      if (!snapshotContains(snapshot, sessionId, current.projectId)) {
        return;
      }
      this.store.applySnapshot(snapshot);
      return;
    }

    const state = writerStateFrom(
      confirmed,
      sessionId,
      current.projectId,
    );
    if (state === null) {
      return;
    }
    if (
      state.projectId !== null &&
      state.projectId !== current.projectId
    ) {
      return;
    }
    this.updateWriterRow(state);
  }

  private updateWriterRow(state: ConfirmedWriterState): void {
    const projectId = state.projectId ?? this.store.activeProjectId;
    if (projectId === null) {
      return;
    }
    this.store.applyWriter(
      projectId,
      state.sessionId,
      state.writerTabId,
      state.status ?? undefined,
    );
  }

  private selection(): Selection {
    return {
      projectId: this.store.activeProjectId,
      sessionId: this.store.activeSessionId,
    };
  }
}

/**
 * Decode the wire error emitted by H09/H11 into the busy card model.
 *
 * The server sends ``{code: 2001, message, data: {details: {...}}}``.
 * Local tests and older callers may put the same fields directly on the
 * error, so both shapes are accepted.
 */
export function parseWorktreeBusy(
  error: unknown,
  context: ParseContext = {},
): WorktreeBusy | null {
  const diagnostic = diagnosticFrom(
    error,
    context.sessionId ?? null,
    context.targetTabId ?? null,
  );
  if (
    diagnostic.code !== WORKTREE_BUSY_CODE &&
    diagnostic.code !== "WORKTREE_BUSY" &&
    diagnostic.code !== "worktree_busy"
  ) {
    return null;
  }
  const details = errorDetails(error);
  return {
    sessionId: diagnostic.sessionId,
    ownerTabId: diagnostic.ownerTabId,
    targetTabIds: textArray(
      details?.["target_tab_ids"] ??
        details?.["targetTabIds"] ??
        details?.["available_tab_ids"] ??
        details?.["availableTabIds"],
    ),
    diagnostic,
  };
}

function diagnosticFrom(
  error: unknown,
  fallbackSessionId: string | null,
  fallbackTargetTabId: string | null,
): HandoffDiagnostic {
  const root = asRecord(error);
  const data = asRecord(root?.["data"]);
  const details = asRecord(data?.["details"]) ?? asRecord(root?.["details"]);
  return {
    code: errorCode(root) ?? errorCode(data),
    message:
      text(root?.["message"]) ??
      text(data?.["message"]) ??
      (typeof error === "string" && error.length > 0
        ? error
        : "session.handoff failed"),
    hint: text(root?.["hint"]) ?? text(data?.["hint"]),
    retryable:
      booleanValue(root?.["retryable"]) ??
      booleanValue(data?.["retryable"]) ??
      false,
    sessionId:
      nullableText(details, ["session_id", "sessionId"]) ??
      nullableText(root, ["session_id", "sessionId"]) ??
      fallbackSessionId,
    ownerTabId:
      nullableText(details, ["owner_tab_id", "ownerTabId"]) ??
      nullableText(root, ["owner_tab_id", "ownerTabId"]),
    targetTabId:
      nullableText(details, ["target_tab_id", "targetTabId"]) ??
      nullableText(root, ["target_tab_id", "targetTabId"]) ??
      fallbackTargetTabId,
  };
}

function unwrapRpcResult(value: unknown): unknown {
  const root = asRecord(value);
  if (root === null) {
    return value;
  }
  return asRecord(root["result"]) ?? value;
}

function writerStateFrom(
  value: unknown,
  fallbackSessionId: string,
  fallbackProjectId: string | null,
): ConfirmedWriterState | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const state = asRecord(root["state"]) ?? root;
  const writer = writerField(state);
  if (writer === undefined) {
    return null;
  }
  return {
    sessionId:
      text(state["session_id"]) ??
      text(state["sessionId"]) ??
      fallbackSessionId,
    projectId:
      text(state["project_id"]) ??
      text(state["projectId"]) ??
      fallbackProjectId,
    writerTabId: writer,
    status: text(state["status"]),
  };
}

function writerField(
  value: Readonly<Record<string, unknown>>,
): string | null | undefined {
  for (const name of ["writer_tab_id", "writerTabId", "owner_tab_id", "ownerTabId"]) {
    if (!(name in value)) {
      continue;
    }
    const field = value[name];
    if (field === null) {
      return null;
    }
    if (typeof field === "string") {
      return field;
    }
  }
  return undefined;
}

function asSnapshotEnvelope(value: unknown): SnapshotEnvelope | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const snapshot = asRecord(root["snapshot"]);
  if (
    snapshot === null ||
    typeof root["epoch"] !== "string" ||
    !Array.isArray(snapshot["sessions"]) ||
    !Number.isSafeInteger(snapshot["seq"])
  ) {
    return null;
  }
  return root as unknown as SnapshotEnvelope;
}

function snapshotContains(
  envelope: SnapshotEnvelope,
  sessionId: string,
  projectId: string | null,
): boolean {
  return envelope.snapshot.sessions.some(
    (session: SessionSnapshot): boolean =>
      session.session_id === sessionId &&
      (projectId === null || session.project_id === projectId),
  );
}

function errorDetails(
  error: unknown,
): Readonly<Record<string, unknown>> | null {
  const root = asRecord(error);
  const data = asRecord(root?.["data"]);
  return asRecord(data?.["details"]) ?? asRecord(root?.["details"]);
}

function errorCode(
  value: Readonly<Record<string, unknown>> | null,
): number | string | null {
  if (value === null) {
    return null;
  }
  const code = value["code"];
  if (typeof code === "number" && Number.isFinite(code)) {
    return code;
  }
  if (typeof code === "string" && code.length > 0) {
    return code;
  }
  return null;
}

function textArray(value: unknown): readonly string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(
    (item): item is string => typeof item === "string" && item.length > 0,
  );
}

function nullableText(
  value: Readonly<Record<string, unknown>> | null,
  names: readonly string[],
): string | null {
  if (value === null) {
    return null;
  }
  for (const name of names) {
    if (!(name in value)) {
      continue;
    }
    const field = value[name];
    if (field === null) {
      return null;
    }
    if (typeof field === "string") {
      return field;
    }
  }
  return null;
}

function text(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function booleanValue(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function isHandoffRpc(
  value: HandoffRpc | SessionPresenterDependencies,
): value is HandoffRpc {
  return "request" in value && typeof value.request === "function";
}

function requiredId(value: string, field: string): string {
  if (typeof value !== "string" || value.length === 0 || value.includes("\x00")) {
    throw new TypeError(`${field} must be a non-empty string`);
  }
  return value;
}
