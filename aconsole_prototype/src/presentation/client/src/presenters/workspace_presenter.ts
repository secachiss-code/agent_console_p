import type { SnapshotEnvelope } from "../contracts/snapshot";
import { SessionStore } from "../store/session_store";
import type { ShellTerminal, WorkspaceKey } from "../views/shell_view";

/** The live method a composition root may expose for one E2 activation. */
export const FEATURE_ACTIVATE_METHOD = "feature.activate" as const;

/** Alias phrased after the W21 entry point. */
export const WORKSPACE_ACTIVATE_METHOD = FEATURE_ACTIVATE_METHOD;

/** The smallest W03 request surface this presenter needs. */
export interface WorkspaceRpc {
  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown>;
}

/**
 * The B03 boundary: open one optional E2 capability for a confirmed session.
 *
 * The composition root maps ``profileId`` to the concrete feature/factory.
 * The returned value may be a ``FeatureHandle``-shaped object, a snapshot
 * envelope, or an object carrying both. PTY ownership stays on the server;
 * the browser only keeps its own client subscription.
 */
export interface WorkspaceActivationPort {
  activate(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown>;
}

export type WorkspaceActivationFunction = (
  projectId: string,
  sessionId: string,
  profileId: string,
) => Promise<unknown>;

/** The part of W18's shell this presenter drives. */
export interface WorkspaceShell {
  showWorkspace(workspace: WorkspaceKey): void;
  readonly store?: SessionStore;
  readonly terminal?: ShellTerminal | null;
  readonly activeWorkspace?: WorkspaceKey | null;
  readonly workspace?: WorkspaceKey | null;
  readonly draft?: string;
  getDraft?(workspace?: WorkspaceKey | null): string;
  bindPty?(ptyId: string | null, binding: WorkspacePtyBinding): void;
}

/** The confirmed PTY of one project/session/profile selection. */
export interface WorkspacePtyBinding {
  readonly projectId: string;
  readonly sessionId: string;
  readonly profileId: string;
  readonly ptyId: string | null;
  readonly pid: number | null;
  readonly feature: string | null;
}

export type WorkspaceActivationStatus =
  | "activated"
  | "refused"
  | "invalid-response"
  | "stale";

/** One completed (or deliberately ignored) activation gesture. */
export interface WorkspaceActivationOutcome {
  readonly status: WorkspaceActivationStatus;
  readonly projectId: string;
  readonly sessionId: string;
  readonly profileId: string;
  readonly ptyId: string | null;
  readonly pid: number | null;
  readonly response: unknown;
  readonly error: unknown;
}

export interface WorkspacePresenterDependencies {
  readonly store?: SessionStore;
  readonly shell?: WorkspaceShell | null;
  readonly view?: WorkspaceShell | null;
  readonly rpc?: WorkspaceRpc | null;
  readonly activation?: WorkspaceActivationPort | WorkspaceActivationFunction | null;
  readonly workspace?: WorkspaceActivationPort | WorkspaceActivationFunction | null;
  readonly activate?: WorkspaceActivationFunction | null;
  readonly activateFeature?: WorkspaceActivationFunction | null;
  /** Optional fallback used when the activation answer carries no snapshot. */
  readonly loadSnapshot?: ((projectId: string) => Promise<unknown>) | null;
  /** Called after the current selection has accepted the PTY binding. */
  readonly bindPty?:
    | ((binding: WorkspacePtyBinding, workspace: WorkspaceKey) => void)
    | null;
  readonly onPtyBind?:
    | ((binding: WorkspacePtyBinding, workspace: WorkspaceKey) => void)
    | null;
  readonly activateMethod?: string;
  readonly method?: string;
}

interface DesiredSelection {
  readonly projectId: string;
  readonly sessionId: string;
  readonly profileId: string;
  readonly generation: number;
}

interface ConfirmedSelection {
  readonly workspace: WorkspaceKey;
  readonly profileId: string;
  readonly binding: WorkspacePtyBinding;
  readonly subscription: unknown;
}

interface ParsedActivation {
  readonly projectId: string | null;
  readonly sessionId: string | null;
  readonly snapshot: SnapshotEnvelope | null;
  readonly ptyId: string | null;
  readonly pid: number | null;
  readonly feature: string | null;
  readonly subscription: unknown;
}

/** A rejected activation answer that must not replace the current workspace. */
export class WorkspaceActivationError extends Error {
  readonly reason: string;

  constructor(message: string, reason: string) {
    super(message);
    this.name = "WorkspaceActivationError";
    this.reason = reason;
  }
}

/**
 * Open a session selected in the sidebar and bind its PTY to that workspace.
 *
 * Every call increments the selection generation before awaiting the B03
 * activation. A snapshot and PTY binding are applied only when both the
 * generation and the requested project/session still match. A late answer for
 * an older selection releases only its own client subscription; it never
 * rewrites the store, the shell, or the active terminal. Stopping the PTY
 * itself belongs to the server lifecycle (B03).
 *
 * Drafts stay in W04's SessionStore under ``(projectId, sessionId)``. This
 * presenter never clears them, so returning to a session restores its draft.
 */
export class WorkspacePresenter {
  private readonly storeValue: SessionStore;

  private readonly shellValue: WorkspaceShell | null;

  private readonly rpcValue: WorkspaceRpc | null;

  private readonly activationValue: WorkspaceActivationPort | null;

  private readonly activationFunction: WorkspaceActivationFunction | null;

  private readonly loadSnapshotValue:
    | ((projectId: string) => Promise<unknown>)
    | null;

  private readonly bindPtyValue:
    | ((binding: WorkspacePtyBinding, workspace: WorkspaceKey) => void)
    | null;

  private readonly activateMethodValue: string;

  private generationValue = 0;

  private desiredValue: DesiredSelection | null = null;

  private confirmedValue: ConfirmedSelection | null = null;

  private pendingValue = 0;

  private ignoredValue = 0;

  private errorValue: unknown = null;

  private outcomeValue: WorkspaceActivationOutcome | null = null;

  constructor(dependencies: WorkspacePresenterDependencies);
  constructor(
    rpc: WorkspaceRpc,
    store: SessionStore,
    shell?: WorkspaceShell | null,
  );
  constructor(
    store: SessionStore,
    shell?: WorkspaceShell | null,
    activation?: WorkspaceActivationPort | WorkspaceActivationFunction | null,
  );
  constructor(
    dependenciesOrRpcOrStore:
      | WorkspacePresenterDependencies
      | WorkspaceRpc
      | SessionStore,
    storeOrShell?: SessionStore | WorkspaceShell | null,
    shellOrActivation?:
      | WorkspaceShell
      | WorkspaceActivationPort
      | WorkspaceActivationFunction
      | null,
  ) {
    if (isWorkspaceRpc(dependenciesOrRpcOrStore)) {
      if (!isSessionStore(storeOrShell)) {
        throw new TypeError("WorkspacePresenter requires a SessionStore");
      }
      this.storeValue = storeOrShell;
      this.shellValue = isWorkspaceShell(shellOrActivation)
        ? shellOrActivation
        : null;
      this.rpcValue = dependenciesOrRpcOrStore;
      this.activationValue = null;
      this.activationFunction = null;
      this.loadSnapshotValue = null;
      this.bindPtyValue = null;
      this.activateMethodValue = FEATURE_ACTIVATE_METHOD;
      return;
    }

    if (isSessionStore(dependenciesOrRpcOrStore)) {
      this.storeValue = dependenciesOrRpcOrStore;
      this.shellValue = isWorkspaceShell(storeOrShell) ? storeOrShell : null;
      const activation = isWorkspaceShell(shellOrActivation)
        ? { port: null, function: null }
        : normalizeActivation(shellOrActivation);
      this.rpcValue = null;
      this.activationValue = activation.port;
      this.activationFunction = activation.function;
      this.loadSnapshotValue = null;
      this.bindPtyValue = null;
      this.activateMethodValue = FEATURE_ACTIVATE_METHOD;
      return;
    }

    const dependencies = dependenciesOrRpcOrStore;
    this.shellValue = dependencies.shell ?? dependencies.view ?? null;
    this.storeValue =
      dependencies.store ?? this.shellValue?.store ?? new SessionStore();
    this.rpcValue = dependencies.rpc ?? null;
    const activation = normalizeActivation(
      dependencies.activation ??
        dependencies.workspace ??
        dependencies.activate ??
        dependencies.activateFeature ??
        null,
    );
    this.activationValue = activation.port;
    this.activationFunction =
      activation.function ??
      dependencies.activate ??
      dependencies.activateFeature ??
      null;
    this.loadSnapshotValue = dependencies.loadSnapshot ?? null;
    this.bindPtyValue =
      dependencies.bindPty ?? dependencies.onPtyBind ?? null;
    this.activateMethodValue =
      dependencies.activateMethod ??
      dependencies.method ??
      FEATURE_ACTIVATE_METHOD;
  }

  /** Monotonic selection generation; it changes before every activation. */
  get selectionGeneration(): number {
    return this.generationValue;
  }

  /** True while at least one activation waits for its answer. */
  get pending(): boolean {
    return this.pendingValue > 0;
  }

  get pendingCount(): number {
    return this.pendingValue;
  }

  /** Number of late answers released because the selection moved on. */
  get ignoredResponses(): number {
    return this.ignoredValue;
  }

  get lastError(): unknown {
    return this.errorValue;
  }

  get error(): unknown {
    return this.errorValue;
  }

  get lastOutcome(): WorkspaceActivationOutcome | null {
    return this.outcomeValue;
  }

  /** The confirmed workspace, or the store selection before the first open. */
  get activeWorkspace(): WorkspaceKey | null {
    if (this.confirmedValue !== null) {
      return copyWorkspace(this.confirmedValue.workspace);
    }
    const projectId = this.storeValue.activeProjectId;
    const sessionId = this.storeValue.activeSessionId;
    return projectId === null || sessionId === null
      ? null
      : { projectId, sessionId };
  }

  get workspace(): WorkspaceKey | null {
    return this.activeWorkspace;
  }

  get activeProjectId(): string | null {
    return this.activeWorkspace?.projectId ?? null;
  }

  get activeSessionId(): string | null {
    return this.activeWorkspace?.sessionId ?? null;
  }

  get activeProfileId(): string | null {
    return this.confirmedValue?.profileId ?? null;
  }

  get activePtyId(): string | null {
    return this.confirmedValue?.binding.ptyId ?? null;
  }

  get ptyId(): string | null {
    return this.activePtyId;
  }

  get activePid(): number | null {
    return this.confirmedValue?.binding.pid ?? null;
  }

  get ptyBinding(): WorkspacePtyBinding | null {
    const binding = this.confirmedValue?.binding;
    return binding === undefined ? null : copyBinding(binding);
  }

  get resources(): WorkspacePtyBinding | null {
    return this.ptyBinding;
  }

  /** The confirmed draft of the active workspace; absent text is empty. */
  get draft(): string {
    if (this.shellValue !== null) {
      if (typeof this.shellValue.getDraft === "function") {
        return this.shellValue.getDraft();
      }
      if (typeof this.shellValue.draft === "string") {
        return this.shellValue.draft;
      }
    }
    const workspace = this.activeWorkspace;
    return workspace === null
      ? ""
      : this.storeValue.getDraft(workspace.projectId, workspace.sessionId);
  }

  /** Draft under an explicit stable key, or the active workspace's draft. */
  getDraft(
    projectId: string | null = this.activeProjectId,
    sessionId: string | null = this.activeSessionId,
  ): string {
    if (projectId === null || sessionId === null) {
      return "";
    }
    return this.storeValue.getDraft(projectId, sessionId);
  }

  /**
   * Open one project/session with the selected CLI profile.
   *
   * Invalid identifiers are programming errors and reject before the
   * generation changes or any I/O starts. A handled refusal resolves with the
   * previous confirmed workspace intact and exposes ``lastError``.
   */
  async activate(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<void> {
    const safeProject = requiredId(projectId, "projectId");
    const safeSession = requiredId(sessionId, "sessionId");
    const safeProfile = requiredId(profileId, "profileId");
    const generation = this.generationValue + 1;
    this.generationValue = generation;
    this.desiredValue = {
      projectId: safeProject,
      sessionId: safeSession,
      profileId: safeProfile,
      generation,
    };
    this.errorValue = null;
    this.pendingValue += 1;

    try {
      let response: unknown;
      try {
        response = await this.invokeActivation(
          safeProject,
          safeSession,
          safeProfile,
        );
      } catch (error) {
        if (!this.isCurrent(generation, safeProject, safeSession)) {
          this.recordStale(safeProject, safeSession, safeProfile, null, error);
          return;
        }
        this.errorValue = error;
        this.outcomeValue = this.outcome(
          "refused",
          safeProject,
          safeSession,
          safeProfile,
          null,
          null,
          null,
          error,
        );
        return;
      }

      if (!this.isCurrent(generation, safeProject, safeSession)) {
        releaseClientSubscription(response);
        this.recordStale(
          safeProject,
          safeSession,
          safeProfile,
          response,
          null,
        );
        return;
      }

      let parsed = parseActivation(response);
      if (
        parsed.snapshot === null &&
        this.loadSnapshotValue !== null
      ) {
        try {
          const loaded = await this.loadSnapshotValue(safeProject);
          if (!this.isCurrent(generation, safeProject, safeSession)) {
            releaseClientSubscription(response);
            this.recordStale(
              safeProject,
              safeSession,
              safeProfile,
              response,
              null,
            );
            return;
          }
          parsed = {
            ...parsed,
            snapshot: snapshotFrom(loaded) ?? parsed.snapshot,
          };
        } catch (error) {
          releaseClientSubscription(response);
          if (!this.isCurrent(generation, safeProject, safeSession)) {
            this.recordStale(
              safeProject,
              safeSession,
              safeProfile,
              response,
              error,
            );
            return;
          }
          this.errorValue = error;
          this.outcomeValue = this.outcome(
            "refused",
            safeProject,
            safeSession,
            safeProfile,
            null,
            null,
            null,
            error,
          );
          return;
        }
      }

      const mismatch = activationMismatch(
        parsed,
        safeProject,
        safeSession,
      );
      if (mismatch !== null) {
        releaseClientSubscription(response);
        this.errorValue = mismatch;
        this.outcomeValue = this.outcome(
          "invalid-response",
          safeProject,
          safeSession,
          safeProfile,
          parsed.ptyId,
          parsed.pid,
          response,
          mismatch,
        );
        return;
      }

      try {
        this.applySnapshot(parsed.snapshot, safeProject, safeSession);
        this.commit(safeProject, safeSession, safeProfile, parsed);
      } catch (error) {
        releaseClientSubscription(response);
        if (!this.isCurrent(generation, safeProject, safeSession)) {
          this.recordStale(
            safeProject,
            safeSession,
            safeProfile,
            response,
            error,
          );
          return;
        }
        this.errorValue = error;
        this.outcomeValue = this.outcome(
          "refused",
          safeProject,
          safeSession,
          safeProfile,
          parsed.ptyId,
          parsed.pid,
          response,
          error,
        );
        return;
      }

      this.outcomeValue = this.outcome(
        "activated",
        safeProject,
        safeSession,
        safeProfile,
        parsed.ptyId,
        parsed.pid,
        response,
        null,
      );
    } finally {
      this.pendingValue = Math.max(0, this.pendingValue - 1);
    }
  }

  /** Alias used by a sidebar row. */
  open(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<void> {
    return this.activate(projectId, sessionId, profileId);
  }

  openSession(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<void> {
    return this.activate(projectId, sessionId, profileId);
  }

  activateSession(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<void> {
    return this.activate(projectId, sessionId, profileId);
  }

  /** Release the current client subscription; server PTYs are not stopped. */
  clear(): void {
    const confirmed = this.confirmedValue;
    this.confirmedValue = null;
    this.desiredValue = null;
    this.generationValue += 1;
    if (confirmed !== null) {
      releaseClientSubscription(confirmed.subscription);
    }
  }

  dispose(): void {
    this.clear();
  }

  private async invokeActivation(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> {
    if (this.activationFunction !== null) {
      return this.activationFunction(projectId, sessionId, profileId);
    }
    const port = this.activationValue;
    if (port !== null) {
      const target = port as unknown as Readonly<Record<string, unknown>>;
      for (const name of ["activate", "open", "select", "start"]) {
        const candidate = target[name];
        if (typeof candidate === "function") {
          return (candidate as WorkspaceActivationFunction).call(
            port,
            projectId,
            sessionId,
            profileId,
          );
        }
      }
    }
    const rpc = this.rpcValue;
    if (rpc !== null) {
      return rpc.request(this.activateMethodValue, {
        project_id: projectId,
        session_id: sessionId,
        profile_id: profileId,
      });
    }
    throw new Error("WorkspacePresenter has no activation source");
  }

  private applySnapshot(
    snapshot: SnapshotEnvelope | null,
    projectId: string,
    sessionId: string,
  ): void {
    if (snapshot === null) {
      return;
    }
    if (
      snapshot.snapshot.sessions.length === 0 ||
      snapshot.snapshot.sessions.some(
        (session) => session.project_id !== projectId,
      ) ||
      !snapshot.snapshot.sessions.some(
        (session) => session.session_id === sessionId,
      )
    ) {
      throw new WorkspaceActivationError(
        "activation snapshot does not contain the requested workspace",
        "snapshot-mismatch",
      );
    }

    const outcome = this.storeValue.applySnapshot(snapshot);
    if (outcome.status === "project-mismatch" || outcome.status === "invalid") {
      throw new WorkspaceActivationError(
        `activation snapshot was rejected: ${outcome.status}`,
        "snapshot-rejected",
      );
    }
    if (
      !outcome.accepted &&
      outcome.status !== "stale-snapshot" &&
      outcome.status !== "retired-snapshot"
    ) {
      throw new WorkspaceActivationError(
        `activation snapshot was rejected: ${outcome.status}`,
        "snapshot-rejected",
      );
    }
  }

  private commit(
    projectId: string,
    sessionId: string,
    profileId: string,
    parsed: ParsedActivation,
  ): void {
    const workspace: WorkspaceKey = { projectId, sessionId };
    if (this.shellValue !== null) {
      this.shellValue.showWorkspace(workspace);
    } else {
      this.storeValue.selectSession(projectId, sessionId);
    }

    const binding: WorkspacePtyBinding = {
      projectId,
      sessionId,
      profileId,
      ptyId: parsed.ptyId,
      pid: parsed.pid,
      feature: parsed.feature,
    };
    const previous = this.confirmedValue;
    if (
      previous !== null &&
      previous.subscription !== parsed.subscription
    ) {
      releaseClientSubscription(previous.subscription);
    }
    this.confirmedValue = {
      workspace,
      profileId,
      binding,
      subscription: parsed.subscription,
    };
    this.bindTerminal(workspace, binding);
  }

  private bindTerminal(
    workspace: WorkspaceKey,
    binding: WorkspacePtyBinding,
  ): void {
    if (this.shellValue !== null && typeof this.shellValue.bindPty === "function") {
      this.shellValue.bindPty(binding.ptyId, binding);
    }
    const terminal = this.shellValue?.terminal ?? null;
    if (terminal !== null) {
      const binder = terminal as ShellTerminal & {
        bindPty?: (ptyId: string | null, binding: WorkspacePtyBinding) => void;
      };
      if (typeof binder.bindPty === "function") {
        binder.bindPty(binding.ptyId, binding);
      } else {
        const target = terminal as unknown as Record<string, unknown>;
        if ("activePtyId" in target) {
          target["activePtyId"] = binding.ptyId;
        } else if ("ptyId" in target) {
          target["ptyId"] = binding.ptyId;
        }
      }
    }
    this.bindPtyValue?.(binding, copyWorkspace(workspace));
  }

  private isCurrent(
    generation: number,
    projectId: string,
    sessionId: string,
  ): boolean {
    return (
      this.generationValue === generation &&
      this.desiredValue?.generation === generation &&
      this.desiredValue.projectId === projectId &&
      this.desiredValue.sessionId === sessionId
    );
  }

  private recordStale(
    projectId: string,
    sessionId: string,
    profileId: string,
    response: unknown,
    error: unknown,
  ): void {
    this.ignoredValue += 1;
    this.outcomeValue = this.outcome(
      "stale",
      projectId,
      sessionId,
      profileId,
      null,
      null,
      response,
      error,
    );
  }

  private outcome(
    status: WorkspaceActivationStatus,
    projectId: string,
    sessionId: string,
    profileId: string,
    ptyId: string | null,
    pid: number | null,
    response: unknown,
    error: unknown,
  ): WorkspaceActivationOutcome {
    return {
      status,
      projectId,
      sessionId,
      profileId,
      ptyId,
      pid,
      response,
      error,
    };
  }
}

/** Alias for callers that name the API after the selected workspace. */
export { WorkspacePresenter as SessionWorkspacePresenter };

function parseActivation(value: unknown): ParsedActivation {
  const candidates = activationCandidates(value);
  let ptyId: string | null = null;
  let pid: number | null = null;
  let feature: string | null = null;
  let subscription: unknown = null;
  let snapshot: SnapshotEnvelope | null = null;
  let projectId: string | null = null;
  let sessionId: string | null = null;

  for (const candidate of candidates) {
    snapshot ??= snapshotFrom(candidate);
    projectId ??= firstText(candidate["project_id"], candidate["projectId"]);
    sessionId ??= firstText(candidate["session_id"], candidate["sessionId"]);
    const pty = firstRecord(
      candidate["pty"],
      candidate["terminal"],
      candidate["binding"],
      candidate["resource"],
      candidate["resources"],
      candidate,
    );
    if (pty !== null) {
      ptyId ??= firstText(
        pty["pty_id"],
        pty["ptyId"],
        pty["terminal_id"],
        pty["terminalId"],
        pty["uuid"],
      );
      pid ??= firstInteger(pty["pid"], pty["process_id"], pty["processId"]);
      feature ??= firstText(pty["feature"], candidate["feature"]);
    }
    for (const name of ["feature", "kind"]) {
      feature ??= firstText(candidate[name]);
    }
    subscription ??=
      candidate["subscription"] ??
      candidate["clientSubscription"] ??
      candidate["client_subscription"] ??
      (typeof candidate["unsubscribe"] === "function"
        ? candidate
        : null);
  }

  return {
    projectId,
    sessionId,
    snapshot,
    ptyId,
    pid,
    feature,
    subscription,
  };
}

function activationCandidates(
  value: unknown,
): readonly Readonly<Record<string, unknown>>[] {
  const found: Readonly<Record<string, unknown>>[] = [];
  const seen = new Set<object>();
  const visit = (candidate: unknown, depth: number): void => {
    const record = asRecord(candidate);
    if (record === null || seen.has(record) || depth > 4) {
      return;
    }
    seen.add(record);
    found.push(record);
    visit(record["result"], depth + 1);
    visit(record["data"], depth + 1);
    visit(record["handle"], depth + 1);
    visit(record["response"], depth + 1);
    visit(record["resource"], depth + 1);
    visit(record["resources"], depth + 1);
    visit(record["state"], depth + 1);
    visit(record["snapshot"], depth + 1);
  };
  visit(value, 0);
  return found;
}

function snapshotFrom(value: unknown): SnapshotEnvelope | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  if (isSnapshotEnvelope(root)) {
    return root as unknown as SnapshotEnvelope;
  }
  const nested = asRecord(root["snapshot"]);
  if (nested !== null && isSnapshotEnvelope(root, nested)) {
    return root as unknown as SnapshotEnvelope;
  }
  return null;
}

function isSnapshotEnvelope(
  value: Readonly<Record<string, unknown>>,
  snapshot: Readonly<Record<string, unknown>> | null = asRecord(
    value["snapshot"],
  ),
): boolean {
  return (
    typeof value["epoch"] === "string" &&
    value["epoch"].length > 0 &&
    snapshot !== null &&
    Array.isArray(snapshot["sessions"]) &&
    typeof snapshot["seq"] === "number" &&
    Number.isSafeInteger(snapshot["seq"]) &&
    snapshot["seq"] >= 0
  );
}

function activationMismatch(
  parsed: ParsedActivation,
  projectId: string,
  sessionId: string,
): WorkspaceActivationError | null {
  if (parsed.projectId !== null && parsed.projectId !== projectId) {
    return new WorkspaceActivationError(
      "activation answered for another project",
      "project-mismatch",
    );
  }
  if (parsed.sessionId !== null && parsed.sessionId !== sessionId) {
    return new WorkspaceActivationError(
      "activation answered for another session",
      "session-mismatch",
    );
  }
  return null;
}

function releaseClientSubscription(value: unknown): void {
  const released = new Set<object>();
  const release = (candidate: unknown): void => {
    const record = asRecord(candidate);
    if (record === null || released.has(record)) {
      return;
    }
    released.add(record);
    for (const name of ["unsubscribe", "dispose", "close"]) {
      const method = record[name];
      if (typeof method === "function") {
        (method as () => void).call(record);
        return;
      }
    }
  };

  const root = asRecord(value);
  if (root === null) {
    return;
  }
  if (typeof root["unsubscribe"] === "function") {
    release(root);
    return;
  }
  for (const name of [
    "subscription",
    "clientSubscription",
    "client_subscription",
  ]) {
    release(root[name]);
  }
  for (const nested of activationCandidates(root)) {
    for (const name of [
      "subscription",
      "clientSubscription",
      "client_subscription",
    ]) {
      release(nested[name]);
    }
  }
}

function normalizeActivation(
  value:
    | WorkspaceActivationPort
    | WorkspaceActivationFunction
    | null
    | undefined,
): {
  readonly port: WorkspaceActivationPort | null;
  readonly function: WorkspaceActivationFunction | null;
} {
  if (typeof value === "function") {
    return { port: null, function: value };
  }
  if (value !== null && value !== undefined && typeof value === "object") {
    return { port: value as WorkspaceActivationPort, function: null };
  }
  return { port: null, function: null };
}

function isWorkspaceRpc(value: unknown): value is WorkspaceRpc {
  const record = asRecord(value);
  return record !== null && typeof record["request"] === "function";
}

function isSessionStore(value: unknown): value is SessionStore {
  const record = asRecord(value);
  return (
    record !== null &&
    typeof record["applySnapshot"] === "function" &&
    typeof record["selectSession"] === "function"
  );
}

function isWorkspaceShell(value: unknown): value is WorkspaceShell {
  const record = asRecord(value);
  return record !== null && typeof record["showWorkspace"] === "function";
}

function copyWorkspace(workspace: WorkspaceKey): WorkspaceKey {
  return {
    projectId: workspace.projectId,
    sessionId: workspace.sessionId,
  };
}

function copyBinding(binding: WorkspacePtyBinding): WorkspacePtyBinding {
  return { ...binding };
}

function firstRecord(
  ...values: readonly unknown[]
): Readonly<Record<string, unknown>> | null {
  for (const value of values) {
    const record = asRecord(value);
    if (record !== null) {
      return record;
    }
  }
  return null;
}

function firstText(...values: readonly unknown[]): string | null {
  for (const value of values) {
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

function firstInteger(...values: readonly unknown[]): number | null {
  for (const value of values) {
    if (typeof value === "number" && Number.isSafeInteger(value)) {
      return value;
    }
    if (typeof value === "string" && /^\d+$/.test(value)) {
      const parsed = Number.parseInt(value, 10);
      if (Number.isSafeInteger(parsed)) {
        return parsed;
      }
    }
  }
  return null;
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function requiredId(value: string, field: string): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value.includes("\x00")
  ) {
    throw new TypeError(`${field} must be a non-empty string`);
  }
  return value;
}
