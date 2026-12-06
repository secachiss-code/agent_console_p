import type { PtyResizeParams } from "../contracts/command";

/** The smallest W03 surface this presenter needs. */
export interface ResizeRpc {
  request(
    method: "pty.resize",
    params: PtyResizeParams,
  ): Promise<unknown>;
}

export interface TerminalPresenterDependencies {
  readonly rpc: ResizeRpc;
  readonly sessionId: string;
}

interface SentGeometry {
  readonly generation: number;
  readonly cols: number;
  readonly rows: number;
}

/**
 * Publish an observed terminal geometry to a PTY at most once per generation.
 *
 * ``lastSent`` is keyed by ``(ptyId, generation)`` and is updated before the
 * RPC leaves, so an immediate duplicate cannot create a second request. A
 * rejected request rolls its entry back, allowing a later retry. Starting a
 * new socket generation clears the whole map: after reconnect the first
 * observation is published again even when its geometry did not change.
 */
export class TerminalPresenter {
  private readonly rpc: ResizeRpc;

  private readonly sessionId: string;

  private generation = 0;

  private readonly lastSent = new Map<string, SentGeometry>();

  private errorValue: unknown = null;

  constructor(rpc: ResizeRpc, sessionId: string);
  constructor(dependencies: TerminalPresenterDependencies);
  constructor(
    rpcOrDependencies: ResizeRpc | TerminalPresenterDependencies,
    sessionId?: string,
  ) {
    if (isResizeRpc(rpcOrDependencies)) {
      if (sessionId === undefined) {
        throw new TypeError("TerminalPresenter requires a session id");
      }
      this.rpc = rpcOrDependencies;
      this.sessionId = requiredId(sessionId, "sessionId");
      return;
    }
    this.rpc = rpcOrDependencies.rpc;
    this.sessionId = requiredId(rpcOrDependencies.sessionId, "sessionId");
  }

  /** The current socket generation, incremented by ``reconnect``. */
  get connectionGeneration(): number {
    return this.generation;
  }

  /** The last asynchronous resize failure, or null. */
  get lastError(): unknown {
    return this.errorValue;
  }

  /**
   * Send ``cols`` × ``rows`` for ``ptyId`` when it differs from the geometry
   * already published in this connection generation.
   *
   * Invalid identifiers and dimensions are programming errors and throw
   * before any RPC is sent.
   */
  publishResize(ptyId: string, cols: number, rows: number): void {
    const safePtyId = requiredId(ptyId, "ptyId");
    const safeCols = positiveInteger(cols, "cols");
    const safeRows = positiveInteger(rows, "rows");
    const generation = this.generation;
    const key = mapKey(safePtyId, generation);
    const previous = this.lastSent.get(key);
    if (previous?.cols === safeCols && previous.rows === safeRows) {
      return;
    }

    const sent: SentGeometry = {
      generation,
      cols: safeCols,
      rows: safeRows,
    };
    this.lastSent.set(key, sent);
    this.errorValue = null;

    let outcome: Promise<unknown>;
    try {
      outcome = this.rpc.request("pty.resize", {
        session_id: this.sessionId,
        pty_id: safePtyId,
        cols: safeCols,
        rows: safeRows,
      });
    } catch (error) {
      this.rollback(key, sent);
      this.errorValue = error;
      throw error;
    }

    void Promise.resolve(outcome).catch((error: unknown) => {
      this.rollback(key, sent);
      this.errorValue = error;
    });
  }

  /** Forget every sent geometry and start a fresh connection generation. */
  reconnect(): void {
    this.generation += 1;
    this.lastSent.clear();
    this.errorValue = null;
  }

  /** Alias for ``reconnect`` when the caller only resets its transport. */
  reset(): void {
    this.reconnect();
  }

  private rollback(key: string, sent: SentGeometry): void {
    if (this.generation !== sent.generation) {
      return;
    }
    if (this.lastSent.get(key) === sent) {
      this.lastSent.delete(key);
    }
  }
}

function mapKey(ptyId: string, generation: number): string {
  return `${generation}\u0000${ptyId}`;
}

function positiveInteger(value: number, field: string): number {
  if (!Number.isSafeInteger(value) || value <= 0) {
    throw new RangeError(`${field} must be a positive integer`);
  }
  return value;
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

function isResizeRpc(
  value: ResizeRpc | TerminalPresenterDependencies,
): value is ResizeRpc {
  return "request" in value && typeof value.request === "function";
}
