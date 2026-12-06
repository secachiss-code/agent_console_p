import { describe, expect, it } from "vitest";

import type { PtyResizeParams } from "../../src/contracts/command";
import {
  TerminalPresenter,
  type ResizeRpc,
} from "../../src/presenters/terminal_presenter";

const SESSION = "ses_w07";
const PTY_A = "00112233-4455-6677-8899-aabbccddeeff";
const PTY_B = "00112233-4455-6677-8899-aabbccddeefe";

interface RpcCall {
  readonly method: "pty.resize";
  readonly params: PtyResizeParams;
}

class FakeResizeRpc implements ResizeRpc {
  readonly calls: RpcCall[] = [];

  private failures = 0;

  failNext(error: unknown): void {
    this.failures += 1;
    this.failure = error;
  }

  private failure: unknown = null;

  request(
    method: "pty.resize",
    params: PtyResizeParams,
  ): Promise<unknown> {
    this.calls.push({ method, params });
    if (this.failures > 0) {
      this.failures -= 1;
      const error = this.failure;
      this.failure = null;
      return Promise.reject(error);
    }
    return Promise.resolve({ cols: params.cols, rows: params.rows });
  }
}

function prepare(): {
  readonly rpc: FakeResizeRpc;
  readonly presenter: TerminalPresenter;
} {
  const rpc = new FakeResizeRpc();
  return { rpc, presenter: new TerminalPresenter(rpc, SESSION) };
}

function geometry(
  calls: readonly RpcCall[],
): Array<readonly [string, number, number]> {
  return calls.map((call) => [
    call.params.pty_id,
    call.params.cols,
    call.params.rows,
  ]);
}

describe("W07 resize publication", () => {
  it("sends 80x24 once, suppresses a duplicate, then sends 100x40 once", () => {
    const { rpc, presenter } = prepare();

    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_A, 100, 40);
    presenter.publishResize(PTY_A, 100, 40);

    expect(rpc.calls).toHaveLength(2);
    expect(rpc.calls.map((call) => call.method)).toEqual([
      "pty.resize",
      "pty.resize",
    ]);
    expect(geometry(rpc.calls)).toEqual([
      [PTY_A, 80, 24],
      [PTY_A, 100, 40],
    ]);
    expect(rpc.calls[0]?.params.session_id).toBe(SESSION);
    expect(rpc.calls[1]?.params.session_id).toBe(SESSION);
  });

  it("treats a changed width or height as new geometry", () => {
    const { rpc, presenter } = prepare();

    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_A, 100, 24);
    presenter.publishResize(PTY_A, 100, 40);

    expect(geometry(rpc.calls)).toEqual([
      [PTY_A, 80, 24],
      [PTY_A, 100, 24],
      [PTY_A, 100, 40],
    ]);
  });

  it("does not resize when an overlay republishes the unchanged geometry", () => {
    const { rpc, presenter } = prepare();
    presenter.publishResize(PTY_A, 80, 24);
    const beforeOverlay = rpc.calls.length;

    // The approval overlay takes focus, then the observer reports the same size.
    presenter.publishResize(PTY_A, 80, 24);

    expect(beforeOverlay).toBe(1);
    expect(rpc.calls).toHaveLength(1);
  });

  it("keeps the last geometry per PTY", () => {
    const { rpc, presenter } = prepare();

    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_B, 80, 24);
    presenter.publishResize(PTY_A, 80, 24);

    expect(geometry(rpc.calls)).toEqual([
      [PTY_A, 80, 24],
      [PTY_B, 80, 24],
    ]);
  });

  it("resends the first geometry after reconnect clears lastSent", () => {
    const { rpc, presenter } = prepare();

    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_A, 80, 24);
    expect(rpc.calls).toHaveLength(1);

    presenter.reconnect();
    expect(presenter.connectionGeneration).toBe(1);
    presenter.publishResize(PTY_A, 80, 24);
    presenter.publishResize(PTY_A, 80, 24);

    expect(rpc.calls).toHaveLength(2);
    expect(geometry(rpc.calls)).toEqual([
      [PTY_A, 80, 24],
      [PTY_A, 80, 24],
    ]);
  });

  it("rejects non-positive or fractional geometry before any RPC", () => {
    const { rpc, presenter } = prepare();
    const invalid: Array<readonly [number, number]> = [
      [0, 24],
      [80, 0],
      [-1, 24],
      [80, -1],
      [80.5, 24],
      [80, 24.5],
      [Number.NaN, 24],
      [80, Number.POSITIVE_INFINITY],
    ];

    for (const [cols, rows] of invalid) {
      expect(() => presenter.publishResize(PTY_A, cols, rows)).toThrow(
        RangeError,
      );
    }
    expect(() => presenter.publishResize("", 80, 24)).toThrow(TypeError);
    expect(rpc.calls).toHaveLength(0);
  });

  it("forgets a rejected geometry so the next observation retries", async () => {
    const { rpc, presenter } = prepare();
    const failure = new Error("pty.resize rejected");
    rpc.failNext(failure);

    presenter.publishResize(PTY_A, 80, 24);
    await Promise.resolve();
    await Promise.resolve();

    expect(rpc.calls).toHaveLength(1);
    expect(presenter.lastError).toBe(failure);

    presenter.publishResize(PTY_A, 80, 24);
    expect(rpc.calls).toHaveLength(2);
    expect(geometry(rpc.calls)).toEqual([
      [PTY_A, 80, 24],
      [PTY_A, 80, 24],
    ]);
  });
});
