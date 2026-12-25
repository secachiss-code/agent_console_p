/**
 * Create one project session through the server.
 *
 * W23 owns the browser side of ``session.create``. The form supplies a stable
 * project, title, and CLI profile; the presenter adds one durable request id
 * for the logical attempt and sends exactly those four fields through W03. The
 * server (H23) remains the only owner of the workspace path, session id, and
 * replay decision.
 *
 * A repeated submit of the same form joins the in-flight request or replays the
 * same ``(project_id, request_id, title, profile_id)`` tuple. The server then
 * answers with the first committed row, so a double click or an uncertain
 * network reply still produces one sidebar row. Changing the title or profile
 * starts another logical attempt and therefore receives another request id.
 *
 * The committed ``SessionSnapshot`` (or a bare row) is applied through W04.
 * W21 activation happens only while the form's project is still the current
 * selection and no newer W23 gesture superseded this one. A refusal or a
 * malformed answer leaves the form values, the active session, and the current
 * sidebar untouched.
 */

import type { CreateSessionParams } from "../contracts/command";
import type { SnapshotEnvelope } from "../contracts/snapshot";
import type { SessionRow } from "../store/session_store";

/** The live method registered by W02/T11 for H23. */
export const CREATE_SESSION_METHOD = "session.create" as const;

/** Alias used by callers that name the constant after the operation. */
export const SESSION_CREATE_METHOD = CREATE_SESSION_METHOD;

/** The only fields H23 accepts from the browser. */
export type { CreateSessionParams };

/**
 * One form submission.
 *
 * Canonical names are camelCase. Snake_case and the W21 wording
 * (``selectedProfile``) are accepted so a form model, an RPC receipt, or an
 * older fixture can use the same entry point without an adapter.
 */
export interface CreateSessionInput {
  readonly projectId?: string;
  readonly project_id?: string;
  readonly title?: string;
  readonly profileId?: string;
  readonly profile_id?: string;
  readonly selectedProfile?: string;
  readonly selectedProfileId?: string;
  readonly selected_profile_id?: string;
  readonly requestId?: string;
  readonly request_id?: string;
}

/** The smallest W03 surface this presenter needs. */
export interface CreateSessionRpc {
  request(
    method: typeof CREATE_SESSION_METHOD,
    params: CreateSessionParams,
  ): Promise<unknown>;
}

/** W21 style activation, either as an object or as a free function. */
export type CreateSessionActivate = (
  projectId: string,
  sessionId: string,
  profileId: string,
) => Promise<unknown> | unknown;

export interface CreateSessionWorkspace {
  activate?(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> | unknown;
  open?(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> | unknown;
  openSession?(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> | unknown;
  activateSession?(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> | unknown;
  showWorkspace?(
    workspace: Readonly<{ projectId: string; sessionId: string }>,
  ): unknown;
  readonly activeProjectId?: string | null;
  readonly activeSessionId?: string | null;
  readonly activeProfileId?: string | null;
  readonly lastError?: unknown;
  readonly lastOutcome?: { readonly status?: string | null } | null;
}

/**
 * The optional form model.
 *
 * W23 never clears these values. The form can therefore keep the entered title
 * and profile after a refusal while the presenter exposes the diagnostic.
 */
export interface CreateSessionForm {
  readonly projectId?: string | null;
  readonly project_id?: string | null;
  readonly title?: string | null;
  readonly profileId?: string | null;
  readonly profile_id?: string | null;
  readonly selectedProfile?: string | null;
  readonly selected_profile?: string | null;
  setError?(error: unknown): void;
  showError?(error: unknown): void;
  showCreated?(row: SessionRow): void;
  onCreated?(row: SessionRow): void;
}

/**
 * The part of W04 used here.
 *
 * ``applySession``-style methods are optional; the real SessionStore currently
 * exposes ``list``/``replace`` for a committed row and those are used as the
 * fallback. A snapshot is always applied through ``applySnapshot`` when it is
 * present, so the normal H23 answer keeps W04's epoch and seq watermark.
 */
export interface CreateSessionStore {
  readonly activeProjectId?: string | null;
  readonly activeSessionId?: string | null;
  applySnapshot?(
    envelope: SnapshotEnvelope,
  ): { readonly accepted?: boolean; readonly status?: string } | unknown;
  applySession?(
    projectId: string,
    row: SessionRow,
  ): unknown;
  applySessionRow?(
    projectId: string,
    row: SessionRow,
  ): unknown;
  applyCreated?(
    projectId: string,
    row: SessionRow,
  ): unknown;
  applyCreatedSession?(
    projectId: string,
    row: SessionRow,
  ): unknown;
  upsertSession?(
    projectId: string,
    row: SessionRow,
  ): unknown;
  list?(projectId?: string | null): readonly SessionRow[];
  replace?(rows: readonly SessionRow[]): void;
  selectSession?(projectId: string, sessionId: string): void;
}

export interface CreateSessionPresenterDependencies {
  readonly rpc: CreateSessionRpc;
  readonly store?: CreateSessionStore | null;
  readonly workspace?: CreateSessionWorkspace | CreateSessionActivate | null;
  readonly activate?: CreateSessionActivate | null;
  readonly open?: CreateSessionActivate | null;
  readonly form?: CreateSessionForm | null;
  readonly view?: CreateSessionForm | null;
  readonly requestIdFactory?: (() => string) | null;
  readonly createRequestId?: (() => string) | null;
  readonly makeRequestId?: (() => string) | null;
  readonly getSelection?:
    | (() => Readonly<{
        projectId?: string | null;
        project_id?: string | null;
        sessionId?: string | null;
        session_id?: string | null;
      }> | null)
    | null;
  readonly selectSession?:
    | ((projectId: string, sessionId: string) => void)
    | null;
}

export type CreateSessionStatus =
  | "created"
  | "refused"
  | "invalid-response"
  | "stale"
  | "activation-failed";

/** One completed (or deliberately ignored) create gesture. */
export interface CreateSessionOutcome {
  readonly status: CreateSessionStatus;
  readonly projectId: string;
  readonly sessionId: string | null;
  readonly profileId: string;
  readonly requestId: string;
  readonly title: string;
  readonly row: SessionRow | null;
  readonly snapshot: SnapshotEnvelope | null;
  readonly response: unknown;
  readonly error: unknown;
  readonly stale: boolean;
}

interface NormalizedInput {
  readonly projectId: string;
  readonly title: string;
  readonly profileId: string;
  readonly requestId: string | null;
}

interface ParsedCreation {
  readonly row: SessionRow | null;
  readonly snapshot: SnapshotEnvelope | null;
  readonly error: unknown | null;
  readonly message: string | null;
}

interface ActivationResult {
  readonly error: unknown;
  readonly refused: boolean;
}

const UNWRAP_KEYS = [
  "result",
  "data",
  "response",
  "payload",
  "created",
  "session",
  "row",
  "session_snapshot",
  "sessionSnapshot",
  "snapshot",
  "state",
] as const;

/**
 * Drive the create form one logical attempt at a time.
 *
 * ``createSession`` resolves with the committed ``SessionRow`` on success. A
 * handled refusal or malformed response resolves with ``null`` after recording
 * ``lastError``/``lastOutcome`` so the form can stay open with its values and
 * the previous active workspace intact.
 */
export class CreateSessionPresenter {
  private readonly rpc: CreateSessionRpc;

  private readonly store: CreateSessionStore | null;

  private readonly workspace: CreateSessionWorkspace | CreateSessionActivate | null;

  private readonly activateFunction: CreateSessionActivate | null;

  private readonly form: CreateSessionForm | null;

  private readonly requestIdFactory: () => string;

  private readonly selectionSource: CreateSessionPresenterDependencies["getSelection"];

  private readonly selectSessionCallback:
    | ((projectId: string, sessionId: string) => void)
    | null;

  private readonly requestIds = new Map<string, string>();

  private readonly pendingTasks = new Map<string, Promise<SessionRow | null>>();

  private readonly notifiedSessions = new Set<string>();

  private operationSeq = 0;

  private latestToken = 0;

  private inputValue: NormalizedInput | null = null;

  private rowValue: SessionRow | null = null;

  private requestIdValue: string | null = null;

  private outcomeValue: CreateSessionOutcome | null = null;

  private errorValue: unknown = null;

  constructor(dependencies: CreateSessionPresenterDependencies);
  constructor(
    rpc: CreateSessionRpc,
    store?: CreateSessionStore | null,
    workspace?: CreateSessionWorkspace | CreateSessionActivate | null,
  );
  constructor(
    dependenciesOrRpc: CreateSessionPresenterDependencies | CreateSessionRpc,
    store?: CreateSessionStore | null,
    workspace?: CreateSessionWorkspace | CreateSessionActivate | null,
  ) {
    if (isCreateSessionRpc(dependenciesOrRpc)) {
      this.rpc = dependenciesOrRpc;
      this.store = store ?? null;
      this.workspace = workspace ?? null;
      this.activateFunction = null;
      this.form = null;
      this.requestIdFactory = defaultRequestId;
      this.selectionSource = null;
      this.selectSessionCallback = null;
      return;
    }

    this.rpc = dependenciesOrRpc.rpc;
    this.store = dependenciesOrRpc.store ?? null;
    this.workspace =
      dependenciesOrRpc.workspace ??
      dependenciesOrRpc.activate ??
      dependenciesOrRpc.open ??
      null;
    this.activateFunction =
      dependenciesOrRpc.activate ?? dependenciesOrRpc.open ?? null;
    this.form = dependenciesOrRpc.form ?? dependenciesOrRpc.view ?? null;
    this.requestIdFactory =
      dependenciesOrRpc.requestIdFactory ??
      dependenciesOrRpc.createRequestId ??
      dependenciesOrRpc.makeRequestId ??
      defaultRequestId;
    this.selectionSource = dependenciesOrRpc.getSelection ?? null;
    this.selectSessionCallback = dependenciesOrRpc.selectSession ?? null;
  }

  /** True while at least one distinct create request waits for its answer. */
  get pending(): boolean {
    return this.pendingTasks.size > 0;
  }

  get pendingCount(): number {
    return this.pendingTasks.size;
  }

  /** Compatibility alias for a form that asks whether submission is busy. */
  get busy(): boolean {
    return this.pendingTasks.size > 0;
  }

  /** The last handled refusal or invalid answer, or null. */
  get lastError(): unknown {
    return this.errorValue;
  }

  get error(): unknown {
    return this.errorValue;
  }

  get lastOutcome(): CreateSessionOutcome | null {
    return this.outcomeValue;
  }

  get outcome(): CreateSessionOutcome | null {
    return this.outcomeValue;
  }

  /** The last committed row, or null after a refusal. */
  get lastSession(): SessionRow | null {
    return this.rowValue;
  }

  get session(): SessionRow | null {
    return this.rowValue;
  }

  /** The exact values of the current/last logical attempt. */
  get lastInput(): CreateSessionInput | null {
    const input = this.inputValue;
    return input === null
      ? null
      : {
          projectId: input.projectId,
          title: input.title,
          profileId: input.profileId,
          ...(input.requestId === null
            ? {}
            : { requestId: input.requestId }),
        };
  }

  get formValues(): CreateSessionInput | null {
    return this.lastInput;
  }

  get projectId(): string | null {
    return this.inputValue?.projectId ?? this.formProjectId();
  }

  get title(): string | null {
    return this.inputValue?.title ?? this.formTitle();
  }

  get profileId(): string | null {
    return this.inputValue?.profileId ?? this.formProfileId();
  }

  get selectedProfile(): string | null {
    return this.profileId;
  }

  get requestId(): string | null {
    return this.requestIdValue;
  }

  get lastRequestId(): string | null {
    return this.requestIdValue;
  }

  isPending(requestId?: string): boolean {
    if (requestId === undefined) {
      return this.pendingTasks.size > 0;
    }
    for (const key of this.pendingTasks.keys()) {
      if (key.startsWith(`${requestId}\u0000`)) {
        return true;
      }
    }
    return false;
  }

  /**
   * Return the stable request id for one form payload.
   *
   * An explicit id is always honoured. A generated id stays attached to the
   * same ``(project, title, profile)`` tuple until ``resetAttempt`` is called.
   */
  requestIdFor(input: CreateSessionInput): string {
    const normalized = this.normalize(input);
    return this.pickRequestId(normalized);
  }

  /** Forget the id of one payload so the next submit starts a new attempt. */
  resetAttempt(input?: CreateSessionInput): void {
    if (input === undefined) {
      this.requestIds.clear();
      this.requestIdValue = null;
      return;
    }
    const normalized = this.normalize(input);
    const key = payloadKey(normalized);
    this.requestIds.delete(key);
    if (this.inputValue !== null && payloadKey(this.inputValue) === key) {
      this.requestIdValue = null;
    }
  }

  /** Alias used by a form's "new session" button. */
  beginAttempt(input?: CreateSessionInput): void {
    this.resetAttempt(input);
  }

  /**
   * Submit the create form.
   *
   * A concurrent repeat with the same request id and payload joins the first
   * promise. A later repeat is sent again with the same id; H23 makes that
   * safe. Invalid ids or an empty title are programming errors and reject
   * before any request id is reserved or I/O starts.
   */
  createSession(input: CreateSessionInput): Promise<SessionRow | null>;
  createSession(
    projectId: string,
    title: string,
    selectedProfile: string,
    requestId?: string,
  ): Promise<SessionRow | null>;
  async createSession(
    inputOrProject: CreateSessionInput | string,
    title?: string,
    selectedProfile?: string,
    requestId?: string,
  ): Promise<SessionRow | null> {
    const input =
      typeof inputOrProject === "string"
        ? {
            projectId: inputOrProject,
            title,
            profileId: selectedProfile,
            requestId,
          }
        : inputOrProject;
    const normalized = this.normalize(input);
    const attempt: NormalizedInput = {
      ...normalized,
      requestId: this.pickRequestId(normalized),
    };
    const key = payloadKey(attempt);
    const existing = this.pendingTasks.get(key);
    if (existing !== undefined) {
      return existing;
    }

    this.inputValue = attempt;
    this.requestIdValue = attempt.requestId;
    this.errorValue = null;
    const token = ++this.operationSeq;
    this.latestToken = token;
    const task = this.runCreate(attempt, token);
    this.pendingTasks.set(key, task);
    void task.then(
      () => this.clearPending(key, task),
      () => this.clearPending(key, task),
    );
    return task;
  }

  /** Alias matching the form/card wording. */
  submit(input: CreateSessionInput): Promise<SessionRow | null>;
  submit(
    projectId: string,
    title: string,
    selectedProfile: string,
    requestId?: string,
  ): Promise<SessionRow | null>;
  submit(
    inputOrProject: CreateSessionInput | string,
    title?: string,
    selectedProfile?: string,
    requestId?: string,
  ): Promise<SessionRow | null> {
    if (typeof inputOrProject === "string") {
      return this.createSession(
        inputOrProject,
        title ?? "",
        selectedProfile ?? "",
        requestId,
      );
    }
    return this.createSession(inputOrProject);
  }

  create(
    inputOrProject: CreateSessionInput | string,
    title?: string,
    selectedProfile?: string,
    requestId?: string,
  ): Promise<SessionRow | null> {
    if (typeof inputOrProject === "string") {
      return this.createSession(
        inputOrProject,
        title ?? "",
        selectedProfile ?? "",
        requestId,
      );
    }
    return this.createSession(inputOrProject);
  }

  private async runCreate(
    input: NormalizedInput,
    token: number,
  ): Promise<SessionRow | null> {
    const params: CreateSessionParams = {
      project_id: input.projectId,
      request_id: input.requestId ?? "",
      title: input.title,
      profile_id: input.profileId,
    };

    let response: unknown;
    try {
      response = await this.rpc.request(
        CREATE_SESSION_METHOD,
        params,
      );
    } catch (error) {
      this.refuse(input, error, responseError(error));
      return null;
    }

    const parsed = parseCreation(response, input);
    if (parsed.error !== null) {
      this.refuse(
        input,
        parsed.error,
        parsed.message,
        isInvalidResponse(parsed.error)
          ? "invalid-response"
          : "refused",
      );
      return null;
    }
    const row = parsed.row;
    if (row === null) {
      this.refuse(
        input,
        response,
        "session.create response does not contain a session row",
        "invalid-response",
      );
      return null;
    }

    const current = this.isCurrent(token, input.projectId);
    if (!current) {
      this.recordStale(input, row, parsed.snapshot, response);
      return row;
    }

    if (parsed.snapshot !== null) {
      const applyError = this.applySnapshot(parsed.snapshot, input.projectId);
      if (applyError !== null) {
        this.refuse(
          input,
          applyError,
          responseError(applyError),
          "invalid-response",
        );
        return null;
      }
    }
    this.ensureRow(input.projectId, row);

    this.rowValue = row;
    const activation = await this.activate(row, input.profileId);
    if (activation.refused) {
      this.errorValue = activation.error;
      this.outcomeValue = this.makeOutcome(
        "activation-failed",
        input,
        row,
        parsed.snapshot,
        response,
        activation.error,
        false,
      );
      return row;
    }

    this.errorValue = null;
    this.outcomeValue = this.makeOutcome(
      "created",
      input,
      row,
      parsed.snapshot,
      response,
      null,
      false,
    );
    this.notifyCreated(row);
    return row;
  }

  private normalize(input: CreateSessionInput): NormalizedInput {
    const rawProject = presentValue(input.projectId, input.project_id);
    const projectId = requiredId(
      rawProject ?? this.formProjectId() ?? "",
      "projectId",
    );
    const rawTitle = presentValue(input.title);
    const title = requiredId(
      rawTitle ?? this.formTitle() ?? "",
      "title",
    );
    const rawProfile = presentValue(
      input.profileId,
      input.profile_id,
      input.selectedProfile,
      input.selectedProfileId,
      input.selected_profile_id,
    );
    const profileId = requiredId(
      rawProfile ?? this.formProfileId() ?? "",
      "profileId",
    );
    const rawRequestId = presentValue(
      input.requestId,
      input.request_id,
    );
    const explicitRequestId =
      rawRequestId === null
        ? null
        : requiredId(rawRequestId, "requestId");
    return {
      projectId,
      title,
      profileId,
      requestId: explicitRequestId,
    };
  }

  private pickRequestId(input: NormalizedInput): string {
    const key = payloadKey(input);
    const existing = this.requestIds.get(key);
    if (input.requestId !== null) {
      this.requestIds.set(key, input.requestId);
      return input.requestId;
    }
    if (existing !== undefined) {
      return existing;
    }
    const created = requiredId(this.requestIdFactory(), "requestId");
    this.requestIds.set(key, created);
    return created;
  }

  private isCurrent(token: number, projectId: string): boolean {
    if (token !== this.latestToken) {
      return false;
    }
    const current = this.currentProjectId();
    return current === null || current === projectId;
  }

  private currentProjectId(): string | null {
    const selection = this.selectionSource?.();
    if (selection !== null && selection !== undefined) {
      const projectId = firstText(
        selection.projectId,
        selection.project_id,
      );
      if (projectId !== null) {
        return projectId;
      }
    }
    const storeProject = firstText(this.store?.activeProjectId);
    if (storeProject !== null) {
      return storeProject;
    }
    if (isWorkspaceObject(this.workspace)) {
      return firstText(this.workspace.activeProjectId);
    }
    return null;
  }

  private applySnapshot(
    snapshot: SnapshotEnvelope,
    projectId: string,
  ): unknown | null {
    if (
      snapshot.snapshot.sessions.some(
        (session) => session.project_id !== projectId,
      )
    ) {
      return invalidResponse(
        "session.create snapshot belongs to another project",
        "snapshot-project-mismatch",
      );
    }
    const store = this.store;
    if (store === null || typeof store.applySnapshot !== "function") {
      return null;
    }
    let outcome: unknown;
    try {
      outcome = store.applySnapshot(snapshot);
    } catch (error) {
      return error;
    }
    const record = asRecord(outcome);
    const status = firstText(record?.["status"]);
    if (
      status === "invalid" ||
      status === "project-mismatch" ||
      status === "retired-snapshot"
    ) {
      return invalidResponse(
        `session.create snapshot was rejected: ${status}`,
        "snapshot-rejected",
      );
    }
    return null;
  }

  private ensureRow(projectId: string, row: SessionRow): void {
    const store = this.store;
    if (store === null) {
      return;
    }
    for (const name of [
      "applySession",
      "applySessionRow",
      "applyCreated",
      "applyCreatedSession",
      "upsertSession",
    ] as const) {
      const method = store[name];
      if (typeof method === "function") {
        const target = method as unknown as (
          ...args: readonly unknown[]
        ) => unknown;
        void (target.length >= 2
          ? target.call(store, projectId, row)
          : target.call(store, row));
        return;
      }
    }

    const rows = store.list?.(projectId);
    if (rows === undefined) {
      return;
    }
    if (rows.some((item) => item.sessionId === row.sessionId)) {
      return;
    }
    if (typeof store.replace !== "function") {
      return;
    }
    const next = rows
      .filter((item) => item.sessionId !== row.sessionId)
      .map(toSessionRow);
    next.push(row);
    store.replace(next);
  }

  private async activate(
    row: SessionRow,
    profileId: string,
  ): Promise<ActivationResult> {
    if (this.isAlreadyActive(row.sessionId, profileId)) {
      return { error: null, refused: false };
    }

    const target = this.workspace;
    if (target === null) {
      this.selectSession(row.projectId ?? "", row.sessionId);
      return { error: null, refused: false };
    }

    try {
      if (typeof target === "function") {
        await target(row.projectId ?? "", row.sessionId, profileId);
      } else if (isWorkspaceObject(target)) {
        const method = activationMethod(target);
        if (method === null) {
          this.selectSession(row.projectId ?? "", row.sessionId);
          return { error: null, refused: false };
        }
        await method(row.projectId ?? "", row.sessionId, profileId);
        const status = target.lastOutcome?.status ?? null;
        if (
          status !== null &&
          status !== "activated"
        ) {
          return {
            error:
              target.lastError ??
              invalidResponse(
                `workspace activation was ${status}`,
                status,
              ),
            refused: true,
          };
        }
        if (target.lastError !== undefined && target.lastError !== null) {
          return { error: target.lastError, refused: true };
        }
      }
    } catch (error) {
      return { error, refused: true };
    }

    this.selectSession(row.projectId ?? "", row.sessionId);
    return { error: null, refused: false };
  }

  private isAlreadyActive(sessionId: string, profileId: string): boolean {
    const projectId = this.currentProjectId();
    const storeSession = firstText(this.store?.activeSessionId);
    const workspace = isWorkspaceObject(this.workspace)
      ? this.workspace
      : null;
    const activeSession =
      storeSession ?? firstText(workspace?.activeSessionId);
    if (
      projectId === null ||
      activeSession !== sessionId
    ) {
      return false;
    }
    const activeProfile =
      firstText(workspace?.activeProfileId) ?? profileId;
    return activeProfile === profileId;
  }

  private selectSession(projectId: string, sessionId: string): void {
    if (projectId.length === 0 || sessionId.length === 0) {
      return;
    }
    if (
      this.store !== null &&
      typeof this.store.selectSession === "function"
    ) {
      this.store.selectSession(projectId, sessionId);
    }
    this.selectSessionCallback?.(projectId, sessionId);
  }

  private refuse(
    input: NormalizedInput,
    error: unknown,
    _message: string | null,
    status: CreateSessionStatus = "refused",
  ): void {
    this.errorValue = error;
    this.rowValue = null;
    this.outcomeValue = this.makeOutcome(
      status,
      input,
      null,
      null,
      null,
      error,
      false,
    );
    const form = this.form;
    if (form === null) {
      return;
    }
    try {
      if (typeof form.showError === "function") {
        form.showError(error);
      } else if (typeof form.setError === "function") {
        form.setError(error);
      }
    } catch (formError) {
      this.errorValue = formError;
    }
  }

  private recordStale(
    input: NormalizedInput,
    row: SessionRow,
    snapshot: SnapshotEnvelope | null,
    response: unknown,
  ): void {
    this.rowValue = row;
    this.outcomeValue = this.makeOutcome(
      "stale",
      input,
      row,
      snapshot,
      response,
      null,
      true,
    );
  }

  private notifyCreated(row: SessionRow): void {
    if (this.notifiedSessions.has(row.sessionId)) {
      return;
    }
    this.notifiedSessions.add(row.sessionId);
    const form = this.form;
    if (form === null) {
      return;
    }
    try {
      if (typeof form.showCreated === "function") {
        form.showCreated(row);
      } else if (typeof form.onCreated === "function") {
        form.onCreated(row);
      }
    } catch (error) {
      this.errorValue = error;
    }
  }

  private makeOutcome(
    status: CreateSessionStatus,
    input: NormalizedInput,
    row: SessionRow | null,
    snapshot: SnapshotEnvelope | null,
    response: unknown,
    error: unknown,
    stale: boolean,
  ): CreateSessionOutcome {
    return {
      status,
      projectId: input.projectId,
      sessionId: row?.sessionId ?? null,
      profileId: input.profileId,
      requestId: input.requestId ?? "",
      title: input.title,
      row,
      snapshot,
      response,
      error,
      stale,
    };
  }

  private clearPending(
    key: string,
    task: Promise<SessionRow | null>,
  ): void {
    if (this.pendingTasks.get(key) === task) {
      this.pendingTasks.delete(key);
    }
  }

  private formProjectId(): string | null {
    return firstText(this.form?.projectId, this.form?.project_id);
  }

  private formTitle(): string | null {
    return firstText(this.form?.title);
  }

  private formProfileId(): string | null {
    return firstText(
      this.form?.profileId,
      this.form?.profile_id,
      this.form?.selectedProfile,
      this.form?.selected_profile,
    );
  }
}

/** Alias for callers that prefer the shorter presenter name. */
export { CreateSessionPresenter as SessionCreatePresenter };

export type { SessionRow } from "../store/session_store";

/** The server's refusal to repeat a request whose session was deleted since. */
export function isDeletedSession(error: unknown): boolean {
  const data = (error as { data?: { details?: { check?: unknown } } } | null)?.data;
  return data?.details?.check === "session_deleted";
}

/** Build the exact H23 request tuple from a normalized form value. */
export function createSessionParams(
  input: CreateSessionInput,
  requestId: string,
): CreateSessionParams {
  return {
    project_id: requiredId(
      firstText(input.projectId, input.project_id) ?? "",
      "projectId",
    ),
    request_id: requiredId(requestId, "requestId"),
    title: requiredId(firstText(input.title) ?? "", "title"),
    profile_id: requiredId(
      firstText(
        input.profileId,
        input.profile_id,
        input.selectedProfile,
        input.selectedProfileId,
        input.selected_profile_id,
      ) ?? "",
      "profileId",
    ),
  };
}

function parseCreation(
  value: unknown,
  input: NormalizedInput,
): ParsedCreation {
  const root = asRecord(value);
  if (root === null) {
    return invalidParsed(
      "session.create response is not an object",
      "invalid-response",
    );
  }

  const responseError = errorEnvelope(root);
  if (responseError !== null) {
    return {
      row: null,
      snapshot: null,
      error: responseError,
      message: responseMessage(responseError),
    };
  }

  const records = discoveryRecords(root);
  for (const record of records) {
    const responseProfile = firstText(
      record["profile_id"],
      record["profileId"],
      record["agent_id"],
      record["agentId"],
    );
    if (responseProfile !== null && responseProfile !== input.profileId) {
      return invalidParsed(
        "session.create response confirms another profile",
        "profile-mismatch",
      );
    }
  }
  const snapshot = records
    .map((record) => snapshotFrom(record))
    .find((candidate): candidate is SnapshotEnvelope => candidate !== null) ??
    null;
  if (
    snapshot !== null &&
    snapshot.snapshot.sessions.some(
      (session) => session.project_id !== input.projectId,
    )
  ) {
    return invalidParsed(
      "session.create snapshot belongs to another project",
      "snapshot-project-mismatch",
    );
  }

  for (const record of records) {
    const row = rowFrom(record, input);
    if (row !== null) {
      return { row, snapshot, error: null, message: null };
    }
  }

  if (snapshot !== null) {
    const row = rowFromSnapshot(snapshot, input);
    if (row !== null) {
      return { row, snapshot, error: null, message: null };
    }
  }

  return invalidParsed(
    "session.create response does not contain a session row",
    "missing-session",
  );
}

function rowFrom(
  record: Readonly<Record<string, unknown>>,
  input: NormalizedInput,
): SessionRow | null {
  const sessionId = firstText(record["session_id"], record["sessionId"]);
  const worktreePath = firstText(
    record["worktree_path"],
    record["worktreePath"],
  );
  const genericId = firstText(record["id"]);
  const explicitProject = firstText(
    record["project_id"],
    record["projectId"],
  );
  const hasRowShape =
    sessionId !== null ||
    worktreePath !== null ||
    (genericId !== null &&
      (explicitProject !== null || firstText(record["title"]) !== null));
  if (!hasRowShape) {
    return null;
  }
  const projectId =
    firstText(record["project_id"], record["projectId"]) ??
    input.projectId;
  if (projectId !== input.projectId) {
    return null;
  }
  const responseProfile = firstText(
    record["profile_id"],
    record["profileId"],
    record["agent_id"],
    record["agentId"],
  );
  if (responseProfile !== null && responseProfile !== input.profileId) {
    return null;
  }
  const id = sessionId ?? genericId;
  if (id === null) {
    return null;
  }
  return {
    sessionId: id,
    projectId,
    title: firstText(record["title"], record["name"]) ?? input.title,
    status: firstText(record["status"], record["state"]) ?? "active",
    writerTabId:
      firstText(record["writer_tab_id"], record["writerTabId"]) ?? null,
    ...(record["web"] === true ? { web: true } : {}),
  };
}

function rowFromSnapshot(
  snapshot: SnapshotEnvelope,
  input: NormalizedInput,
): SessionRow | null {
  const sessions = snapshot.snapshot.sessions;
  if (sessions.length === 0) {
    return null;
  }
  const matchingTitle = sessions.filter(
    (session) =>
      session.project_id === input.projectId &&
      session.title === input.title,
  );
  const session =
    matchingTitle.at(-1) ??
    sessions.filter((item) => item.project_id === input.projectId).at(-1) ??
    null;
  if (session === null) {
    return null;
  }
  return {
    sessionId: session.session_id,
    projectId: session.project_id,
    title: session.title,
    status: session.status,
    writerTabId: session.writer_tab_id ?? null,
    ...(session.web === true ? { web: true } : {}),
  };
}

function discoveryRecords(
  root: Readonly<Record<string, unknown>>,
): readonly Readonly<Record<string, unknown>>[] {
  const found: Readonly<Record<string, unknown>>[] = [];
  const seen = new Set<object>();
  const visit = (value: unknown, depth: number): void => {
    const record = asRecord(value);
    if (record === null || seen.has(record) || depth > 5) {
      return;
    }
    seen.add(record);
    found.push(record);
    for (const key of UNWRAP_KEYS) {
      visit(record[key], depth + 1);
    }
  };
  visit(root, 0);
  return found;
}

function snapshotFrom(value: unknown): SnapshotEnvelope | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const snapshot = asRecord(record["snapshot"]);
  if (
    typeof record["epoch"] === "string" &&
    record["epoch"].length > 0 &&
    snapshot !== null &&
    Array.isArray(snapshot["sessions"]) &&
    typeof snapshot["seq"] === "number" &&
    Number.isSafeInteger(snapshot["seq"])
  ) {
    return record as unknown as SnapshotEnvelope;
  }
  return null;
}

function errorEnvelope(
  root: Readonly<Record<string, unknown>>,
): unknown | null {
  const error = root["error"];
  if (error !== undefined && error !== null) {
    return error;
  }
  if (root["ok"] === false || root["success"] === false) {
    return root;
  }
  return null;
}

function responseError(value: unknown): string | null {
  return responseMessage(value);
}

function responseMessage(value: unknown): string | null {
  const root = asRecord(value);
  if (root === null) {
    return typeof value === "string" && value.length > 0 ? value : null;
  }
  const data = asRecord(root["data"]);
  return (
    firstText(root["message"], root["detail"]) ??
    firstText(data?.["message"], data?.["detail"]) ??
    null
  );
}

function invalidParsed(
  message: string,
  reason: string,
): ParsedCreation {
  return {
    row: null,
    snapshot: null,
    error: invalidResponse(message, reason),
    message,
  };
}

function invalidResponse(message: string, reason: string): Error {
  const error = new Error(message);
  error.name = "CreateSessionResponseError";
  Object.defineProperty(error, "reason", {
    value: reason,
    enumerable: true,
  });
  return error;
}

function isInvalidResponse(value: unknown): boolean {
  const record = asRecord(value);
  return record?.["name"] === "CreateSessionResponseError";
}

function toSessionRow(row: SessionRow): SessionRow {
  return {
    sessionId: row.sessionId,
    projectId: row.projectId,
    title: row.title,
    status: row.status,
    writerTabId: row.writerTabId,
    ...(row.web === true ? { web: true } : {}),
  };
}

function payloadKey(input: NormalizedInput): string {
  return [
    input.projectId,
    input.title,
    input.profileId,
  ].join("\u0000");
}

function activationMethod(
  target: CreateSessionWorkspace,
): CreateSessionActivate | null {
  for (const name of [
    "activate",
    "open",
    "openSession",
    "activateSession",
  ] as const) {
    const method = target[name];
    if (typeof method === "function") {
      return method.bind(target) as CreateSessionActivate;
    }
  }
  if (typeof target.showWorkspace === "function") {
    return ((projectId: string, sessionId: string): unknown =>
      target.showWorkspace?.({ projectId, sessionId })) as CreateSessionActivate;
  }
  return null;
}

function isWorkspaceObject(
  value: CreateSessionWorkspace | CreateSessionActivate | null,
): value is CreateSessionWorkspace {
  return typeof value === "object" && value !== null;
}

function isCreateSessionRpc(
  value: CreateSessionPresenterDependencies | CreateSessionRpc,
): value is CreateSessionRpc {
  return "request" in value && typeof value.request === "function";
}

function defaultRequestId(): string {
  const cryptoApi = globalThis.crypto as
    | { readonly randomUUID?: () => string }
    | undefined;
  if (typeof cryptoApi?.randomUUID === "function") {
    return cryptoApi.randomUUID();
  }
  return `req_${Date.now().toString(36)}_${Math.random()
    .toString(36)
    .slice(2, 10)}`;
}

function firstText(...values: readonly unknown[]): string | null {
  for (const value of values) {
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

/**
 * The first explicitly supplied form field, including an empty string.
 *
 * An absent field falls through to the form model; an empty one reaches
 * ``requiredId`` and rejects, so clearing a required input cannot silently
 * reuse the previous title or profile.
 */
function presentValue(...values: readonly unknown[]): string | null {
  for (const value of values) {
    if (value === undefined || value === null) {
      continue;
    }
    return typeof value === "string" ? value : (value as string);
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
