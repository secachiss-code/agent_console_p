import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { WsClient } from "../../src/transport/ws_client";

interface RpcFrame {
  readonly jsonrpc: "2.0";
  readonly id: number;
  readonly method: string;
  readonly params: Readonly<Record<string, unknown>>;
}

class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  static instances: FakeWebSocket[] = [];

  readyState = FakeWebSocket.OPEN;

  binaryType: BinaryType = "blob";

  readonly sent: string[] = [];

  onmessage: ((event: MessageEvent) => void) | null = null;

  onclose: ((event: CloseEvent) => void) | null = null;

  onerror: ((event: Event) => void) | null = null;

  throwOnSend: Error | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(data: string): void {
    if (this.throwOnSend !== null) {
      throw this.throwOnSend;
    }
    this.sent.push(data);
  }

  close(): void {
    this.disconnect();
  }

  disconnect(): void {
    if (this.readyState === FakeWebSocket.CLOSED) {
      return;
    }
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({} as CloseEvent);
  }

  respond(id: number, result: unknown): void {
    this.emit({ jsonrpc: "2.0", id, result });
  }

  fail(id: number, error: unknown): void {
    this.emit({ jsonrpc: "2.0", id, error });
  }

  emit(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }

  frames(): RpcFrame[] {
    return this.sent.map((raw) => JSON.parse(raw) as RpcFrame);
  }
}

function connectClient(options?: {
  readonly requestTimeoutMs?: number;
}): { client: WsClient; socket: FakeWebSocket } {
  const client = new WsClient("ws://fake.test/rpc", options);
  client.connect();
  const socket = FakeWebSocket.instances.at(-1);
  if (socket === undefined) {
    throw new Error("fake socket was not created");
  }
  return { client, socket };
}

describe("W03 RPC response matching", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("routes replies in reverse order and empties the pending map", async () => {
    const { client, socket } = connectClient();
    const first = client.request("app.snapshot", { project_id: "prj-1" });
    const second = client.request("pty.create", { session_id: "ses-1" });

    expect(socket.frames().map((frame) => frame.id)).toEqual([1, 2]);
    expect(client.pendingCount).toBe(2);

    socket.respond(2, { pty_id: "pty-2" });
    socket.respond(1, { seq: 9, sessions: [], nodes: [] });

    await expect(second).resolves.toEqual({ pty_id: "pty-2" });
    await expect(first).resolves.toEqual({
      seq: 9,
      sessions: [],
      nodes: [],
    });
    expect(client.pendingCount).toBe(0);
  });

  it("ignores a duplicate and an unknown response id", async () => {
    const { client, socket } = connectClient();
    const first = client.request("app.snapshot", { project_id: "prj-2" });
    const second = client.request("pty.create", { session_id: "ses-2" });

    socket.respond(2, "second");
    socket.respond(1, "first");
    socket.respond(2, "duplicate");
    socket.respond(999, "unknown");

    await expect(first).resolves.toBe("first");
    await expect(second).resolves.toBe("second");
    expect(client.pendingCount).toBe(0);
  });

  it("delivers an error response to the request that owns the id", async () => {
    const { client, socket } = connectClient();
    const resized = client.request("pty.resize", {
      session_id: "ses-3",
      pty_id: "pty-3",
      cols: 80,
      rows: 24,
    });
    const stopped = client.request("pty.stop", {
      session_id: "ses-3",
      pty_id: "pty-3",
    });
    const error = { code: -32010, message: "stop denied" };
    const stoppedAssertion = expect(stopped).rejects.toEqual(error);

    socket.fail(2, error);
    await stoppedAssertion;

    expect(client.pendingCount).toBe(1);
    socket.respond(1, { cols: 80, rows: 24 });
    await expect(resized).resolves.toEqual({ cols: 80, rows: 24 });
    expect(client.pendingCount).toBe(0);
  });

  it("rejects every remaining wait when the socket disconnects", async () => {
    const { client, socket } = connectClient();
    const first = client.request("app.snapshot", { project_id: "prj-4" });
    const second = client.request("pty.create", { session_id: "ses-4" });
    const firstAssertion = expect(first).rejects.toThrow(/disconnected/i);
    const secondAssertion = expect(second).rejects.toThrow(/disconnected/i);

    socket.disconnect();

    await firstAssertion;
    await secondAssertion;
    expect(client.pendingCount).toBe(0);
  });

  it("times out only the expired request and releases its entry", async () => {
    vi.useFakeTimers();
    const { client, socket } = connectClient({ requestTimeoutMs: 50 });
    const request = client.request("pty.create", { session_id: "ses-5" });
    const assertion = expect(request).rejects.toThrow(/timed out/i);

    expect(client.pendingCount).toBe(1);
    await vi.advanceTimersByTimeAsync(49);
    expect(client.pendingCount).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    await assertion;

    expect(client.pendingCount).toBe(0);
    socket.respond(1, { pty_id: "late" });
    expect(client.pendingCount).toBe(0);
  });

  it("removes a request when send throws", async () => {
    const { client, socket } = connectClient();
    const failure = new Error("send failed");
    socket.throwOnSend = failure;

    const request = client.request("pty.create", { session_id: "ses-6" });

    await expect(request).rejects.toBe(failure);
    expect(client.pendingCount).toBe(0);
  });

  it("ignores a late response from the previous socket", async () => {
    const { client, socket: oldSocket } = connectClient();
    const stale = client.request("app.snapshot", { project_id: "old" });
    const staleAssertion = expect(stale).rejects.toThrow(/reconnecting/i);

    client.connect();
    const newSocket = FakeWebSocket.instances[1];
    if (newSocket === undefined) {
      throw new Error("replacement socket was not created");
    }
    await staleAssertion;

    const current = client.request("app.snapshot", { project_id: "new" });
    oldSocket.respond(2, "stale");
    expect(client.pendingCount).toBe(1);

    newSocket.respond(2, { seq: 2, sessions: [], nodes: [] });
    await expect(current).resolves.toEqual({
      seq: 2,
      sessions: [],
      nodes: [],
    });
    expect(client.pendingCount).toBe(0);
  });

  it("rejects in-flight work on dispose", async () => {
    const { client } = connectClient();
    const request = client.request("pty.create", { session_id: "ses-8" });
    const assertion = expect(request).rejects.toThrow(/disposed/i);

    client.dispose();

    await assertion;
    expect(client.pendingCount).toBe(0);
    await expect(
      client.request("pty.create", { session_id: "ses-8" }),
    ).rejects.toThrow(/not open/i);
  });
});
