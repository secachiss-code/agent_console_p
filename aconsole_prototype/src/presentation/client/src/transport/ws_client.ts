import { liveRpcMethods, type LiveRpcMethod } from "../contracts/catalog";
import type {
  AcceptCommitParams,
  AcquireWriterParams,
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
  PtySubscribeParams,
  RegisterAdditionParams,
  ReleaseWriterParams,
  RestoreParams,
  ReturnToQueueParams,
  StreamSubscribeParams,
  SupersedeParams,
} from "../contracts/command";
import type { SnapshotEnvelope } from "../contracts/snapshot";

type JsonValue =
  | null | boolean | number | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

export type RpcParams = Readonly<Record<string, JsonValue>>;

interface MethodParams {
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
  readonly "pty.resize": PtyResizeParams;
  readonly "pty.subscribe": PtySubscribeParams;
  readonly "pty.stop": PtyStopParams;
}

export type Params<M extends LiveRpcMethod> = M extends keyof MethodParams
  ? MethodParams[M]
  : RpcParams;

interface MethodResults {
  readonly "app.snapshot": SnapshotEnvelope;
}

export type Result<M extends LiveRpcMethod> = M extends keyof MethodResults
  ? MethodResults[M]
  : unknown;

interface PendingRequest {
  readonly socketGeneration: number;
  readonly timer: ReturnType<typeof setTimeout>;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason: unknown) => void;
}

type RpcResponse =
  | { readonly id: number; readonly result: unknown }
  | { readonly id: number; readonly error: unknown };

export interface WsClientOptions {
  readonly requestTimeoutMs?: number;
}

const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;
const SOCKET_OPEN = 1;
const SOCKET_CLOSED = 3;

export class WsClientError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WsClientError";
  }
}

export class WsClient {
  private socket: WebSocket | null = null;

  private nextRequestId = 1;

  private socketGeneration = 0;

  private readonly pending = new Map<number, PendingRequest>();

  private readonly requestTimeoutMs: number;

  constructor(
    private readonly url: string,
    options: WsClientOptions = {},
  ) {
    const timeout = options.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    if (!Number.isFinite(timeout) || timeout <= 0) {
      throw new RangeError("RPC request timeout must be a positive number");
    }
    this.requestTimeoutMs = timeout;
  }

  get pendingCount(): number {
    return this.pending.size;
  }

  connect(): void {
    const previous = this.socket;
    if (previous !== null) {
      const previousGeneration = this.socketGeneration;
      this.socket = null;
      this.rejectGeneration(
        previousGeneration,
        new WsClientError("WebSocket reconnecting"),
      );
      if (previous.readyState !== SOCKET_CLOSED) {
        previous.close();
      }
    }

    this.socketGeneration += 1;
    const generation = this.socketGeneration;
    const socket = new WebSocket(this.url);
    socket.binaryType = "arraybuffer";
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

  dispose(): void {
    const socket = this.socket;
    const generation = this.socketGeneration;
    this.socket = null;
    this.rejectGeneration(
      generation,
      new WsClientError("WebSocket client disposed"),
    );
    this.socketGeneration += 1;
    if (socket !== null && socket.readyState !== SOCKET_CLOSED) {
      socket.close();
    }
  }

  private handleMessage(event: MessageEvent, generation: number): void {
    if (generation !== this.socketGeneration) {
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

  private handleClose(socket: WebSocket, generation: number): void {
    if (this.socket === socket) {
      this.socket = null;
    }
    this.rejectGeneration(
      generation,
      new WsClientError("WebSocket disconnected"),
    );
  }

  private handleSocketError(socket: WebSocket, generation: number): void {
    if (this.socket === socket) {
      this.socket = null;
    }
    this.rejectGeneration(generation, new WsClientError("WebSocket error"));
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

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function knownMethods(): readonly LiveRpcMethod[] {
  return liveRpcMethods;
}
