import { liveRpcMethods, type LiveRpcMethod } from "../contracts/catalog";
import type { OpenWorkspaceParams, RegisterProfileParams } from "../contracts/browser_command";
import type {
  AcceptCommitParams,
  AcquireWriterParams,
  ActivateFeatureParams,
  CreateSessionParams,
  RemoveApprovalRuleParams,
  AppSnapshotParams,
  ApprovalDecideParams,
  ApprovalReleaseParams,
  ApproveVerifyingParams,
  ArchiveParams,
  CancelNodeParams,
  CatchupParams,
  ClaimParams,
  FreezeParams,
  HandoffParams,
  HeartbeatParams,
  IntegrateParams,
  IntegratePreviewParams,
  PlanIdParams,
  PtyCreateParams,
  PtyResizeParams,
  PtyStopParams,
  PtyStatusParams,
  PtySubscribeParams,
  RegisterAdditionParams,
  ReleaseWriterParams,
  RestoreParams,
  ReturnToQueueParams,
  StreamSubscribeParams,
  SupersedeParams,
} from "../contracts/command";
import type { EventDelta, SnapshotEnvelope } from "../contracts/snapshot";
import type { ApplyOutcome, EventCursor } from "../store/session_store";

export type JsonValue =
  | null | boolean | number | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

export type RpcParams = Readonly<Record<string, JsonValue>>;

interface MethodParams {
  readonly "session.create": CreateSessionParams;
  readonly "workspace.open": OpenWorkspaceParams;
  readonly "profile.register": RegisterProfileParams;
  readonly "approval.removeRule": RemoveApprovalRuleParams;
  readonly "feature.activate": ActivateFeatureParams;
  readonly "app.snapshot": AppSnapshotParams;
  readonly "events.catchup": CatchupParams;
  readonly "session.acquireWriter": AcquireWriterParams;
  readonly "session.handoff": HandoffParams;
  readonly "session.releaseWriter": ReleaseWriterParams;
  readonly "session.archive": ArchiveParams;
  readonly "session.restore": RestoreParams;
  readonly "session.integratePreview": IntegratePreviewParams;
  readonly "session.integrate": IntegrateParams;
  readonly "plan.freeze": FreezeParams;
  readonly "plan.registerAddition": RegisterAdditionParams;
  readonly "plan.complete": PlanIdParams;
  readonly "plan.abort": PlanIdParams;
  readonly "node.claim": ClaimParams;
  readonly "node.heartbeat": HeartbeatParams;
  readonly "node.returnToQueue": ReturnToQueueParams;
  readonly "node.acceptCommit": AcceptCommitParams;
  readonly "node.supersede": SupersedeParams;
  readonly "node.cancel": CancelNodeParams;
  readonly "node.approveVerifying": ApproveVerifyingParams;
  readonly "approval.decide": ApprovalDecideParams;
  readonly "stream.subscribe": StreamSubscribeParams;
  readonly "approval.release": ApprovalReleaseParams;
  readonly "pty.create": PtyCreateParams;
  readonly "pty.status": PtyStatusParams;
  readonly "pty.resize": PtyResizeParams;
  readonly "pty.subscribe": PtySubscribeParams;
  readonly "pty.stop": PtyStopParams;
}

export type Params<M extends LiveRpcMethod> = M extends keyof MethodParams
  ? MethodParams[M]
  : RpcParams;

/** The epoch announced by the gateway on ``events.hello``. */
export interface EpochHandshake {
  readonly projectId: string;
  readonly epoch: string;
}

/** One successful ``events.catchup`` reply. */
export interface CatchupBatch {
  readonly epoch?: string;
  readonly latest_seq: number;
  readonly events: readonly EventDelta[];
}

/** An explicit resync marker, when the gateway does not use an RPC error. */
export interface CatchupResync {
  readonly resync_required: true;
  readonly latest_seq?: number;
}

export type CatchupResponse = CatchupBatch | CatchupResync;

interface MethodResults {
  readonly "app.snapshot": SnapshotEnvelope;
  readonly "events.catchup": CatchupResponse;
}

export type Result<M extends LiveRpcMethod> = M extends keyof MethodResults
  ? MethodResults[M]
  : unknown;

/**
 * The subset of ``SessionStore`` that W05 needs.
 *
 * Keeping this structural lets a caller pass the real store or a small spy
 * without making the transport depend on viewport state.
 */
export interface CatchupStore {
  cursor(projectId: string): EventCursor | null;
  applySnapshot(envelope: SnapshotEnvelope): ApplyOutcome;
  applyDelta(delta: EventDelta): ApplyOutcome;
}

interface PendingRequest {
  readonly socketGeneration: number;
  readonly timer: ReturnType<typeof setTimeout>;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason: unknown) => void;
}

interface HelloWaiter {
  readonly projectId: string;
  readonly generation: number;
  readonly resolve: (handshake: EpochHandshake) => void;
  readonly reject: (reason: unknown) => void;
  timer: ReturnType<typeof setTimeout>;
}

interface BufferedLiveEvent {
  readonly delta: EventDelta;
  readonly projectId: string;
  readonly epoch: string | null;
  readonly generation: number;
}

type RpcResponse =
  | { readonly id: number; readonly result: unknown }
  | { readonly id: number; readonly error: unknown };

export interface WsClientOptions {
  readonly requestTimeoutMs?: number;
  readonly helloTimeoutMs?: number;
  readonly store?: CatchupStore;
}

const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
const RESYNC_REQUIRED_CODE = -32001;
const SOCKET_OPEN = 1;
const SOCKET_CLOSED = 3;

/** Ask ``catchUp`` for one more snapshot/catchup pass after a seq gap. */
class RecoveryRetry extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RecoveryRetry";
  }
}

/** The recovery budget is exhausted; the socket must reconnect normally. */
class RecoveryExhausted extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RecoveryExhausted";
  }
}

export class WsClientError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WsClientError";
  }
}

/** The transport lifecycle, independent of snapshot readiness. */
export type WsClientState =
  | "idle"
  | "connecting"
  | "open"
  | "closed"
  | "error"
  | "disposed";

export class WsClient {
  private stateValue: WsClientState = "idle";

  private readonly stateListeners = new Set<(state: WsClientState) => void>();

  private socket: WebSocket | null = null;

  private readonly binaryListeners = new Set<(frame: ArrayBuffer) => void>();

  private readonly noticeListeners = new Set<(method: string) => void>();

  private nextRequestId = 1;

  private socketGeneration = 0;

  private readonly pending = new Map<number, PendingRequest>();

  private readonly requestTimeoutMs: number;

  private readonly helloTimeoutMs: number;

  private readonly store: CatchupStore | null;

  private readonly helloWaiters = new Set<HelloWaiter>();

  private helloValue: (EpochHandshake & { readonly generation: number }) | null =
    null;

  /** Live events held while one project waits for snapshot/catchup. */
  private readonly liveBuffers = new Map<string, BufferedLiveEvent[]>();

  private readonly recovering = new Set<string>();

  private readonly recoveryTasks = new Map<string, Promise<void>>();

  /** One ordered consumer for catchup and live events. */
  private serialTail: Promise<void> = Promise.resolve();

  constructor(
    private readonly url: string,
    options: WsClientOptions = {},
  ) {
    const timeout = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    if (!Number.isFinite(timeout) || timeout <= 0) {
      throw new RangeError("RPC request timeout must be a positive number");
    }
    const helloTimeout = options.helloTimeoutMs ?? timeout;
    if (!Number.isFinite(helloTimeout) || helloTimeout <= 0) {
      throw new RangeError("hello timeout must be a positive number");
    }
    this.requestTimeoutMs = timeout;
    this.helloTimeoutMs = helloTimeout;
    this.store = options.store ?? null;
  }

  get pendingCount(): number {
    return this.pending.size;
  }

  /** The current transport lifecycle. */
  get state(): WsClientState {
    return this.stateValue;
  }

  /** Observe transport lifecycle changes without touching store state. */
  onState(listener: (state: WsClientState) => void): () => void {
    if (typeof listener !== "function") {
      throw new TypeError("listener must be a function");
    }
    this.stateListeners.add(listener);
    return () => {
      this.stateListeners.delete(listener);
    };
  }

  onBinary(listener: (frame: ArrayBuffer) => void): () => void {
    this.binaryListeners.add(listener);
    return () => { this.binaryListeners.delete(listener); };
  }

  /** Observe server notices that only say "read this again", such as approval.changed. */
  onNotice(listener: (method: string) => void): () => void {
    this.noticeListeners.add(listener);
    return () => { this.noticeListeners.delete(listener); };
  }

  sendBinary(frame: ArrayBuffer): boolean {
    const socket = this.socket;
    if (socket === null || socket.readyState !== SOCKET_OPEN) return false;
    socket.send(frame);
    return true;
  }

  /** The handshake of the current socket, when it has already arrived. */
  get handshake(): EpochHandshake | null {
    const hello = this.helloValue;
    return hello === null
      ? null
      : { projectId: hello.projectId, epoch: hello.epoch };
  }

  connect(): void {
    this.setState("connecting");
    const previous = this.socket;
    if (previous !== null) {
      const previousGeneration = this.socketGeneration;
      this.socket = null;
      const error = new WsClientError("WebSocket reconnecting");
      this.rejectGeneration(previousGeneration, error);
      this.rejectHelloWaiters(previousGeneration, error);
      if (previous.readyState !== SOCKET_CLOSED) {
        previous.close();
      }
    }

    this.socketGeneration += 1;
    const generation = this.socketGeneration;
    this.helloValue = null;
    this.liveBuffers.clear();
    this.recovering.clear();
    this.recoveryTasks.clear();
    let socket: WebSocket;
    try {
      socket = new WebSocket(this.url);
    } catch (error) {
      this.setState("error");
      throw error;
    }
    socket.binaryType = "arraybuffer";
    socket.onopen = (): void => {
      if (generation === this.socketGeneration) {
        this.setState("open");
      }
    };
    socket.onmessage = (event: MessageEvent): void => {
      this.handleMessage(event, generation);
    };
    socket.onclose = (): void => {
      this.handleClose(socket, generation);
    };
    socket.onerror = (): void => {
      this.handleSocketError(socket, generation);
    };
    this.socket = socket;
  }

  request<M extends LiveRpcMethod>(
    method: M,
    params: Params<M> = {} as Params<M>,
  ): Promise<Result<M>> {
    const socket = this.socket;
    if (socket === null || socket.readyState !== SOCKET_OPEN) {
      return Promise.reject(new WsClientError("WebSocket is not open"));
    }
    const id = this.nextRequestId;
    if (!Number.isSafeInteger(id)) {
      return Promise.reject(new RangeError("RPC request ids exhausted"));
    }
    this.nextRequestId = id + 1;
    const socketGeneration = this.socketGeneration;

    return new Promise<Result<M>>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.settle({
          id,
          error: new WsClientError(`RPC request ${id} timed out`),
        });
      }, this.requestTimeoutMs);

      this.pending.set(id, {
        socketGeneration,
        timer,
        resolve: resolve as (value: unknown) => void,
        reject,
      });

      try {
        socket.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
      } catch (error) {
        this.settle({ id, error });
      }
    });
  }

  /**
   * Recover one project stream after reconnect or a seq gap.
   *
   * The handshake epoch decides whether the caller's cursor is still usable.
   * A null cursor, a changed epoch, or an ``events.catchup`` resync first takes
   * an authoritative snapshot and then catches up from its watermark. Live
   * events that arrive during this window are buffered and replayed by the same
   * ordered consumer afterwards; already applied seqs are skipped.
   */
  catchUp(projectId: string, cursor: EventCursor | null): Promise<void> {
    if (typeof projectId !== "string" || projectId.length === 0) {
      return Promise.reject(
        new TypeError("projectId must be a non-empty string"),
      );
    }
    const existing = this.recoveryTasks.get(projectId);
    if (existing !== undefined) {
      return existing;
    }
    if (this.store === null) {
      return Promise.reject(
        new WsClientError("catchUp requires a SessionStore"),
      );
    }

    const generation = this.socketGeneration;
    this.recovering.add(projectId);
    let completed = false;
    const task = this.enqueueSerial(async (): Promise<void> => {
      let forceSnapshot = false;
      let initial = cursor;
      let retries = 0;
      try {
        for (;;) {
          try {
            await this.recover(
              projectId,
              initial,
              generation,
              forceSnapshot,
            );
            this.drainLive(projectId, generation);
            completed = true;
            return;
          } catch (error) {
            if (!(error instanceof RecoveryRetry)) {
              throw error;
            }
            if (retries >= 1) {
              this.reconnectAfterFailure(generation);
              throw new WsClientError(
                "event catchup still has a seq gap after retry",
              );
            }
            retries += 1;
            initial = null;
            forceSnapshot = true;
          }
        }
      } catch (error) {
        if (error instanceof RecoveryExhausted) {
          this.reconnectAfterFailure(generation);
          throw new WsClientError(
            "event catchup requires another snapshot after retry",
          );
        }
        throw error;
      } finally {
        if (this.recoveryTasks.get(projectId) === task) {
          this.recovering.delete(projectId);
          this.recoveryTasks.delete(projectId);
          if (!completed) {
            this.liveBuffers.delete(projectId);
          }
        }
      }
    });
    this.recoveryTasks.set(projectId, task);
    return task;
  }

  dispose(): void {
    const socket = this.socket;
    const generation = this.socketGeneration;
    this.socket = null;
    const error = new WsClientError("WebSocket client disposed");
    this.rejectGeneration(generation, error);
    this.rejectHelloWaiters(generation, error);
    this.helloValue = null;
    this.liveBuffers.clear();
    this.recovering.clear();
    this.recoveryTasks.clear();
    this.socketGeneration += 1;
    if (socket !== null && socket.readyState !== SOCKET_CLOSED) {
      socket.close();
    }
    this.binaryListeners.clear();
    this.setState("disposed");
  }

  private handleMessage(event: MessageEvent, generation: number): void {
    if (generation !== this.socketGeneration) {
      return;
    }
    if (event.data instanceof ArrayBuffer) {
      for (const listener of this.binaryListeners) listener(event.data);
      return;
    }
    if (typeof event.data !== "string") {
      return;
    }
    let response: unknown;
    try {
      response = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!isRecord(response)) {
      return;
    }
    const id = response["id"];
    if (
      (id === undefined || id === null) &&
      typeof response["method"] === "string"
    ) {
      this.handleNotification(response, generation);
      return;
    }
    if (typeof id !== "number" || !Number.isSafeInteger(id)) {
      return;
    }
    const hasResult = "result" in response;
    const hasError = "error" in response;
    if (hasResult === hasError) {
      return;
    }
    if (hasError) {
      this.settle({ id, error: response["error"] });
    } else {
      this.settle({ id, result: response["result"] });
    }
  }

  private handleNotification(
    document: Readonly<Record<string, unknown>>,
    generation: number,
  ): void {
    const method = document["method"];
    const params = isRecord(document["params"]) ? document["params"] : null;
    if (typeof method !== "string" || params === null) {
      return;
    }
    if (method === "events.hello") {
      this.handleHello(params, generation);
      return;
    }
    if (method === "events.delta") {
      this.handleLiveDelta(params, generation);
      return;
    }
    if (method === "events.resync") {
      this.handleResync(params);
      return;
    }
    if (generation === this.socketGeneration) {
      for (const listener of [...this.noticeListeners]) listener(method);
    }
  }

  private handleHello(
    params: Readonly<Record<string, unknown>>,
    generation: number,
  ): void {
    const projectId = textField(params, ["project_id", "projectId"]);
    const epoch = textField(params, ["epoch"]);
    if (projectId === null || epoch === null) {
      return;
    }
    this.helloValue = { projectId, epoch, generation };
    for (const waiter of Array.from(this.helloWaiters)) {
      if (
        waiter.generation !== generation ||
        waiter.projectId !== projectId
      ) {
        continue;
      }
      this.helloWaiters.delete(waiter);
      clearTimeout(waiter.timer);
      waiter.resolve({ projectId, epoch });
    }
  }

  private handleLiveDelta(
    params: Readonly<Record<string, unknown>>,
    generation: number,
  ): void {
    const delta = asEventDelta(params);
    if (delta === null) {
      return;
    }
    const meta = deltaMeta(delta);
    const hello = this.helloValue;
    const projectId = meta.projectId ?? hello?.projectId ?? null;
    if (projectId === null) {
      return;
    }
    const event: BufferedLiveEvent = {
      delta,
      projectId,
      epoch: meta.epoch ?? hello?.epoch ?? null,
      generation,
    };
    if (this.recovering.has(projectId)) {
      this.bufferLive(event);
      return;
    }
    const task = this.enqueueSerial(async (): Promise<void> => {
      this.applyLiveEvent(event);
    });
    void task.catch(() => undefined);
  }

  private handleResync(params: Readonly<Record<string, unknown>>): void {
    const store = this.store;
    const hello = this.helloValue;
    const projectId =
      textField(params, ["project_id", "projectId"]) ?? hello?.projectId ?? null;
    if (store === null || projectId === null) {
      return;
    }
    if (this.recovering.has(projectId)) {
      return;
    }
    const cursor = store.cursor(projectId);
    void this.catchUp(projectId, cursor).catch(() => undefined);
  }

  private applyLiveEvent(event: BufferedLiveEvent): void {
    if (event.generation !== this.socketGeneration) {
      return;
    }
    if (this.recovering.has(event.projectId)) {
      this.bufferLive(event);
      return;
    }
    const store = this.store;
    if (store === null) {
      return;
    }
    const hello = this.helloValue;
    if (
      hello !== null &&
      event.epoch !== null &&
      event.epoch !== hello.epoch
    ) {
      void this.catchUp(
        event.projectId,
        store.cursor(event.projectId),
      ).catch(() => undefined);
      return;
    }
    const outcome = store.applyDelta(event.delta);
    if (outcome.accepted) {
      return;
    }
    if (
      outcome.status === "duplicate-delta" ||
      outcome.status === "stale-delta"
    ) {
      return;
    }
    if (
      outcome.requiresResync ||
      outcome.status === "gap" ||
      outcome.status === "snapshot-required" ||
      outcome.status === "epoch-mismatch"
    ) {
      void this.catchUp(
        event.projectId,
        outcome.cursor ?? store.cursor(event.projectId),
      ).catch(() => undefined);
    }
  }

  private bufferLive(event: BufferedLiveEvent): void {
    let buffer = this.liveBuffers.get(event.projectId);
    if (buffer === undefined) {
      buffer = [];
      this.liveBuffers.set(event.projectId, buffer);
    }
    buffer.push(event);
  }

  private async recover(
    projectId: string,
    cursor: EventCursor | null,
    generation: number,
    forceSnapshot: boolean,
  ): Promise<void> {
    const hello = await this.waitForHandshake(projectId, generation);
    this.assertCurrent(generation);
    const store = this.requireStore();
    let current = forceSnapshot ? null : cursor ?? store.cursor(projectId);
    if (current === null || current.epoch !== hello.epoch) {
      current = await this.takeSnapshot(projectId, generation);
    }

    let batch = await this.requestCatchup(current, generation);
    if (batch === null) {
      current = await this.takeSnapshot(projectId, generation);
      batch = await this.requestCatchup(current, generation);
      if (batch === null) {
        throw new RecoveryExhausted(
          "events.catchup still requires resync after snapshot",
        );
      }
    }
    this.applyCatchup(projectId, batch, generation);
  }

  private async takeSnapshot(
    projectId: string,
    generation: number,
  ): Promise<EventCursor> {
    const result = await this.request("app.snapshot", {
      project_id: projectId,
    });
    this.assertCurrent(generation);
    const envelope = asSnapshotEnvelope(result);
    if (envelope === null) {
      throw new WsClientError("app.snapshot returned an invalid envelope");
    }
    if (
      envelope.snapshot.sessions.some(
        (session) => session.project_id !== projectId,
      )
    ) {
      throw new WsClientError("app.snapshot returned a foreign project");
    }
    const store = this.requireStore();
    const outcome = store.applySnapshot(envelope);
    if (
      outcome.projectId !== null &&
      outcome.projectId !== projectId
    ) {
      throw new WsClientError("app.snapshot was stored for another project");
    }
    if (outcome.cursor === null) {
      throw new WsClientError("app.snapshot did not produce a cursor");
    }
    if (!outcome.accepted && outcome.status !== "stale-snapshot") {
      throw new WsClientError(
        `app.snapshot was rejected: ${outcome.status}`,
      );
    }
    return {
      epoch: outcome.cursor.epoch,
      seq: outcome.cursor.seq,
    };
  }

  private async requestCatchup(
    cursor: EventCursor,
    generation: number,
  ): Promise<CatchupBatch | null> {
    let result: unknown;
    try {
      result = await this.request("events.catchup", {
        since_seq: cursor.seq,
        epoch: cursor.epoch,
      });
    } catch (error) {
      if (isResyncRequired(error)) {
        return null;
      }
      throw error;
    }
    this.assertCurrent(generation);
    const parsed = asCatchupResponse(result);
    if (parsed === "resync") {
      return null;
    }
    if (parsed === null) {
      throw new WsClientError("events.catchup returned an invalid batch");
    }
    const epoch = parsed.epoch ?? cursor.epoch;
    if (epoch !== cursor.epoch) {
      return null;
    }
    return { ...parsed, epoch };
  }

  private applyCatchup(
    projectId: string,
    batch: CatchupBatch,
    generation: number,
  ): void {
    const store = this.requireStore();
    for (const event of batch.events) {
      this.assertCurrent(generation);
      const outcome = store.applyDelta(event);
      if (outcome.accepted) {
        continue;
      }
      if (
        outcome.status === "duplicate-delta" ||
        outcome.status === "stale-delta"
      ) {
        continue;
      }
      if (
        outcome.requiresResync ||
        outcome.status === "gap" ||
        outcome.status === "snapshot-required" ||
        outcome.status === "epoch-mismatch"
      ) {
        throw new RecoveryRetry(
          `events.catchup did not fill seq for ${projectId}`,
        );
      }
      throw new WsClientError(
        `events.catchup event was rejected: ${outcome.status}`,
      );
    }
    const cursor = store.cursor(projectId);
    if (cursor === null || cursor.seq < batch.latest_seq) {
      throw new RecoveryRetry(
        `events.catchup did not reach latest_seq for ${projectId}`,
      );
    }
  }

  private drainLive(projectId: string, generation: number): void {
    const buffer = this.liveBuffers.get(projectId);
    if (buffer === undefined) {
      return;
    }
    this.liveBuffers.delete(projectId);
    const store = this.requireStore();
    const hello = this.helloValue;
    for (const event of buffer) {
      if (
        event.generation !== generation ||
        event.generation !== this.socketGeneration
      ) {
        continue;
      }
      if (
        hello !== null &&
        event.epoch !== null &&
        event.epoch !== hello.epoch
      ) {
        continue;
      }
      this.assertCurrent(generation);
      const outcome = store.applyDelta(event.delta);
      if (outcome.accepted) {
        continue;
      }
      if (
        outcome.status === "duplicate-delta" ||
        outcome.status === "stale-delta"
      ) {
        continue;
      }
      if (
        outcome.requiresResync ||
        outcome.status === "gap" ||
        outcome.status === "snapshot-required" ||
        outcome.status === "epoch-mismatch"
      ) {
        throw new RecoveryRetry(
          `buffered live event did not follow snapshot for ${projectId}`,
        );
      }
      throw new WsClientError(
        `buffered live event was rejected: ${outcome.status}`,
      );
    }
  }

  private waitForHandshake(
    projectId: string,
    generation: number,
  ): Promise<EpochHandshake> {
    const current = this.helloValue;
    if (
      current !== null &&
      current.generation === generation &&
      current.projectId === projectId
    ) {
      return Promise.resolve({
        projectId: current.projectId,
        epoch: current.epoch,
      });
    }
    if (this.socket === null) {
      return Promise.reject(new WsClientError("WebSocket is not connected"));
    }
    return new Promise<EpochHandshake>((resolve, reject) => {
      const waiter: HelloWaiter = {
        projectId,
        generation,
        resolve,
        reject,
        timer: setTimeout((): void => {
          this.helloWaiters.delete(waiter);
          reject(
            new WsClientError(
              `events.hello timed out for project ${projectId}`,
            ),
          );
        }, this.helloTimeoutMs),
      };
      this.helloWaiters.add(waiter);
    });
  }

  private rejectHelloWaiters(generation: number, error: unknown): void {
    for (const waiter of Array.from(this.helloWaiters)) {
      if (waiter.generation !== generation) {
        continue;
      }
      this.helloWaiters.delete(waiter);
      clearTimeout(waiter.timer);
      waiter.reject(error);
    }
  }

  private assertCurrent(generation: number): void {
    if (generation !== this.socketGeneration) {
      throw new WsClientError("WebSocket generation changed");
    }
  }

  private requireStore(): CatchupStore {
    if (this.store === null) {
      throw new WsClientError("catchUp requires a SessionStore");
    }
    return this.store;
  }

  private reconnectAfterFailure(generation: number): void {
    if (generation !== this.socketGeneration) {
      return;
    }
    this.connect();
  }

  private enqueueSerial<T>(task: () => Promise<T>): Promise<T> {
    const run = this.serialTail.then(task, task);
    this.serialTail = run.then(
      (): void => undefined,
      (): void => undefined,
    );
    return run;
  }

  private handleClose(socket: WebSocket, generation: number): void {
    const current = this.socket === socket;
    if (current) {
      this.socket = null;
      this.helloValue = null;
      this.liveBuffers.clear();
      this.recovering.clear();
      this.recoveryTasks.clear();
    }
    const error = new WsClientError("WebSocket disconnected");
    this.rejectGeneration(generation, error);
    this.rejectHelloWaiters(generation, error);
    if (current) {
      this.setState("closed");
    }
  }

  private handleSocketError(socket: WebSocket, generation: number): void {
    const current = this.socket === socket;
    if (current) {
      this.socket = null;
      this.helloValue = null;
      this.liveBuffers.clear();
      this.recovering.clear();
      this.recoveryTasks.clear();
    }
    const error = new WsClientError("WebSocket error");
    this.rejectGeneration(generation, error);
    this.rejectHelloWaiters(generation, error);
    if (current) {
      this.setState("error");
    }
  }

  private setState(state: WsClientState): void {
    if (this.stateValue === state) {
      return;
    }
    this.stateValue = state;
    for (const listener of Array.from(this.stateListeners)) {
      try {
        listener(state);
      } catch {
        // A view listener must not interrupt socket cleanup or recovery.
      }
    }
  }

  private settle(response: RpcResponse): void {
    const pending = this.pending.get(response.id);
    if (
      pending === undefined ||
      pending.socketGeneration !== this.socketGeneration
    ) {
      return;
    }
    this.pending.delete(response.id);
    clearTimeout(pending.timer);
    if ("error" in response) {
      pending.reject(response.error);
    } else {
      pending.resolve(response.result);
    }
  }

  private rejectGeneration(generation: number, error: unknown): void {
    for (const [id, pending] of this.pending) {
      if (pending.socketGeneration !== generation) {
        continue;
      }
      this.pending.delete(id);
      clearTimeout(pending.timer);
      pending.reject(error);
    }
  }
}

/** True for the RPC error or marker that asks for a snapshot catchup. */
export function isResyncRequired(error: unknown): boolean {
  if (typeof error === "string") {
    return /resync|catchup/i.test(error) && /required|resync/i.test(error);
  }
  const root = isRecord(error) ? error : null;
  const data = root === null ? null : asRecord(root["data"]);
  const nestedError =
    root === null ? null : asRecord(root["error"]);
  const nestedDataError = data === null ? null : asRecord(data["error"]);
  for (const record of [root, nestedError, data, nestedDataError]) {
    if (record === null) {
      continue;
    }
    const code = record["code"];
    if (code === RESYNC_REQUIRED_CODE) {
      return true;
    }
    if (
      typeof code === "string" &&
      /resync/i.test(code) &&
      /required/i.test(code)
    ) {
      return true;
    }
    if (
      record["resync_required"] === true ||
      record["resyncRequired"] === true ||
      record["resync"] === true
    ) {
      return true;
    }
    const name = record["name"];
    if (typeof name === "string" && /RESYNC_REQUIRED/i.test(name)) {
      return true;
    }
    const status = record["status"];
    if (typeof status === "string" && /RESYNC_REQUIRED/i.test(status)) {
      return true;
    }
  }
  return false;
}

function asSnapshotEnvelope(value: unknown): SnapshotEnvelope | null {
  const root = asRecord(unwrapRpcResult(value));
  if (root === null) {
    return null;
  }
  const snapshot = asRecord(root["snapshot"]);
  if (snapshot === null) {
    return null;
  }
  const epoch = textField(root, ["epoch"]);
  const seq = snapshot["seq"];
  if (
    epoch === null ||
    typeof seq !== "number" ||
    !Number.isSafeInteger(seq) ||
    seq < 0 ||
    !Array.isArray(snapshot["sessions"])
  ) {
    return null;
  }
  return root as unknown as SnapshotEnvelope;
}

function asCatchupResponse(
  value: unknown,
): CatchupBatch | "resync" | null {
  const root = asRecord(unwrapRpcResult(value));
  if (root === null) {
    return null;
  }
  if (
    root["resync_required"] === true ||
    root["resyncRequired"] === true ||
    root["resync"] === true ||
    root["status"] === "resync" ||
    root["status"] === "RESYNC_REQUIRED"
  ) {
    return "resync";
  }
  const rawEvents = root["events"];
  if (!Array.isArray(rawEvents)) {
    return null;
  }
  const events: EventDelta[] = [];
  for (const rawEvent of rawEvents) {
    const event = asEventDelta(rawEvent);
    if (event === null) {
      return null;
    }
    events.push(event);
  }
  const epoch = textField(root, ["epoch"]) ?? undefined;
  const latestSeq =
    integerField(root, ["latest_seq", "latestSeq"]) ??
    events.at(-1)?.seq ??
    0;
  return { epoch, latest_seq: latestSeq, events };
}

function asEventDelta(value: unknown): EventDelta | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const seq = record["seq"];
  const eventType = record["event_type"] ?? record["eventType"];
  const body = record["body_json"] ?? record["bodyJson"];
  if (
    typeof seq !== "number" ||
    !Number.isSafeInteger(seq) ||
    seq < 0 ||
    typeof eventType !== "string" ||
    eventType.length === 0 ||
    typeof body !== "string"
  ) {
    return null;
  }
  return { seq, event_type: eventType, body_json: body };
}

function deltaMeta(delta: EventDelta): {
  readonly projectId?: string;
  readonly epoch?: string;
} {
  let parsed: unknown;
  try {
    parsed = JSON.parse(delta.body_json);
  } catch {
    return {};
  }
  const body = asRecord(parsed);
  if (body === null) {
    return {};
  }
  const projectId = textField(body, ["project_id", "projectId"]);
  const epoch = textField(body, ["epoch"]);
  return {
    ...(projectId === null ? {} : { projectId }),
    ...(epoch === null ? {} : { epoch }),
  };
}

function unwrapRpcResult(value: unknown): unknown {
  const root = asRecord(value);
  if (root === null) {
    return value;
  }
  return asRecord(root["result"]) ?? value;
}

function textField(
  value: Readonly<Record<string, unknown>>,
  names: readonly string[],
): string | null {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "string" && field.length > 0) {
      return field;
    }
  }
  return null;
}

function integerField(
  value: Readonly<Record<string, unknown>>,
  names: readonly string[],
): number | null {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "number" && Number.isSafeInteger(field)) {
      return field;
    }
  }
  return null;
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return isRecord(value) ? value : null;
}

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function knownMethods(): readonly LiveRpcMethod[] {
  return liveRpcMethods;
}
