import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  EventDelta,
  SessionSnapshot,
  SnapshotEnvelope,
} from "../../src/contracts/snapshot";
import {
  SessionStore,
  type EventCursor,
} from "../../src/store/session_store";
import {
  isResyncRequired,
  WsClient,
  type CatchupResponse,
} from "../../src/transport/ws_client";

const PROJECT_A = "prj_a";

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

  onSend: ((frame: RpcFrame) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
    const frame = JSON.parse(data) as RpcFrame;
    this.onSend?.(frame);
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

  notify(method: string, params: Readonly<Record<string, unknown>>): void {
    this.emit({ jsonrpc: "2.0", method, params });
  }

  emit(payload: unknown): void {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }

  frames(): RpcFrame[] {
    return this.sent.map((raw) => JSON.parse(raw) as RpcFrame);
  }
}

function session(
  projectId: string,
  sessionId: string,
  title: string,
): SessionSnapshot {
  return {
    session_id: sessionId,
    project_id: projectId,
    title,
    status: "active",
  };
}

function snapshot(
  epoch: string,
  seq: number,
  sessions: readonly SessionSnapshot[],
): SnapshotEnvelope {
  return {
    epoch,
    snapshot: { seq, sessions, nodes: [] },
  };
}

function delta(
  seq: number,
  title: string,
  options: { readonly epoch?: string } = {},
): EventDelta {
  return {
    seq,
    event_type: "session.updated",
    body_json: JSON.stringify({
      project_id: PROJECT_A,
      ...(options.epoch === undefined ? {} : { epoch: options.epoch }),
      session_id: "s",
      title,
    }),
  };
}

function batch(
  epoch: string,
  latestSeq: number,
  events: readonly EventDelta[],
): CatchupResponse {
  return { epoch, latest_seq: latestSeq, events };
}

function connectClient(store: SessionStore): {
  client: WsClient;
  socket: FakeWebSocket;
} {
  const client = new WsClient("ws://fake.test/rpc", {
    store,
    helloTimeoutMs: 1_000,
  });
  client.connect();
  const socket = FakeWebSocket.instances.at(-1);
  if (socket === undefined) {
    throw new Error("fake socket was not created");
  }
  return { client, socket };
}

function cursor(epoch: string, seq: number): EventCursor {
  return { epoch, seq };
}

function acceptedSeqs(store: SessionStore): {
  readonly seen: number[];
  readonly spy: ReturnType<typeof vi.spyOn>;
} {
  const seen: number[] = [];
  const applyDelta = store.applyDelta.bind(store);
  const spy = vi.spyOn(store, "applyDelta").mockImplementation((event) => {
    const outcome = applyDelta(event);
    if (outcome.accepted) {
      seen.push(event.seq);
    }
    return outcome;
  });
  return { seen, spy };
}

describe("W05 cursor recovery", () => {
  beforeEach(() => {
    FakeWebSocket.instances = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("moves a stale cursor through snapshot and applies live seq 11 once", async () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-old", 3, [session(PROJECT_A, "s", "Old title")]),
    );
    store.selectSession(PROJECT_A, "s");
    store.setDraft(PROJECT_A, "s", "local draft");
    const applied = acceptedSeqs(store);
    const { client, socket } = connectClient(store);
    const methods: string[] = [];
    let catchups = 0;

    socket.onSend = (frame: RpcFrame): void => {
      methods.push(frame.method);
      if (frame.method === "app.snapshot") {
        socket.respond(
          frame.id,
          snapshot("epoch-new", 10, [
            session(PROJECT_A, "s", "Snapshot ten"),
          ]),
        );
        return;
      }
      if (frame.method !== "events.catchup") {
        return;
      }
      catchups += 1;
      if (catchups > 1) {
        throw new Error("stale cursor should catch up only after snapshot");
      }
      expect(frame.params).toEqual({
        since_seq: 10,
        epoch: "epoch-new",
      });
      const live = delta(11, "Live eleven", { epoch: "epoch-new" });
      socket.notify("events.delta", live);
      socket.respond(frame.id, batch("epoch-new", 11, [live]));
    };

    socket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-new",
    });

    await client.catchUp(PROJECT_A, cursor("epoch-old", 3));

    expect(methods).toEqual(["app.snapshot", "events.catchup"]);
    expect(applied.seen).toEqual([11]);
    expect(store.cursor(PROJECT_A)).toEqual(cursor("epoch-new", 11));
    expect(store.list()[0]?.title).toBe("Live eleven");
    expect(store.getDraft(PROJECT_A, "s")).toBe("local draft");
  });

  it("takes a fresh snapshot when catchup reports resync, then applies only the fresh seq", async () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 10, [session(PROJECT_A, "s", "Before")]),
    );
    const applied = acceptedSeqs(store);
    const { client, socket } = connectClient(store);
    const methods: string[] = [];
    let snapshots = 0;
    let catchups = 0;

    socket.onSend = (frame: RpcFrame): void => {
      methods.push(frame.method);
      if (frame.method === "app.snapshot") {
        snapshots += 1;
        socket.respond(
          frame.id,
          snapshot("epoch-a", 10, [
            session(PROJECT_A, "s", "Snapshot ten"),
          ]),
        );
        return;
      }
      if (frame.method !== "events.catchup") {
        return;
      }
      catchups += 1;
      if (catchups === 1) {
        const error = {
          code: -32001,
          message: "RESYNC_REQUIRED",
          data: { error: "RESYNC_REQUIRED" },
        };
        expect(isResyncRequired(error)).toBe(true);
        socket.fail(frame.id, error);
        return;
      }
      expect(frame.params).toEqual({
        since_seq: 10,
        epoch: "epoch-a",
      });
      socket.respond(
        frame.id,
        batch("epoch-a", 11, [
          delta(11, "After resync", { epoch: "epoch-a" }),
        ]),
      );
    };

    socket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-a",
    });

    await client.catchUp(PROJECT_A, cursor("epoch-a", 10));

    expect(methods).toEqual([
      "events.catchup",
      "app.snapshot",
      "events.catchup",
    ]);
    expect(snapshots).toBe(1);
    expect(catchups).toBe(2);
    expect(applied.seen).toEqual([11]);
    expect(store.cursor(PROJECT_A)).toEqual(cursor("epoch-a", 11));
    expect(store.list()[0]?.title).toBe("After resync");
    expect(isResyncRequired({ code: -32001 })).toBe(true);
    expect(isResyncRequired({ code: -32602 })).toBe(false);
  });

  it("retries a seq gap once with a snapshot, then reconnects on a second gap", async () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 10, [session(PROJECT_A, "s", "Before")]),
    );
    const { client, socket } = connectClient(store);
    let snapshots = 0;
    let catchups = 0;

    socket.onSend = (frame: RpcFrame): void => {
      if (frame.method === "app.snapshot") {
        snapshots += 1;
        socket.respond(
          frame.id,
          snapshot("epoch-a", 10, [
            session(PROJECT_A, "s", "Snapshot ten"),
          ]),
        );
        return;
      }
      if (frame.method === "events.catchup") {
        catchups += 1;
        socket.respond(
          frame.id,
          batch("epoch-a", 12, [
            delta(12, "Gap twelve", { epoch: "epoch-a" }),
          ]),
        );
      }
    };

    socket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-a",
    });

    await expect(
      client.catchUp(PROJECT_A, cursor("epoch-a", 10)),
    ).rejects.toThrow(/seq gap|catchup/i);

    expect(catchups).toBe(2);
    expect(snapshots).toBe(1);
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(store.cursor(PROJECT_A)).toEqual(cursor("epoch-a", 10));
    expect(store.list()[0]?.title).toBe("Before");
  });

  it("ignores a delayed response and live event from the previous socket", async () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 10, [session(PROJECT_A, "s", "Before")]),
    );
    const { client, socket: oldSocket } = connectClient(store);
    oldSocket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-a",
    });

    const oldIds: number[] = [];
    oldSocket.onSend = (frame: RpcFrame): void => {
      if (frame.method === "events.catchup") {
        oldIds.push(frame.id);
      }
    };
    const oldRecovery = client.catchUp(
      PROJECT_A,
      cursor("epoch-a", 10),
    );
    const oldFailure = oldRecovery.catch((error: unknown) => error);
    await vi.waitFor(() => {
      expect(oldSocket.frames().some((frame) => frame.method === "events.catchup")).toBe(
        true,
      );
    });

    client.connect();
    const newSocket = FakeWebSocket.instances.at(-1);
    if (newSocket === undefined || newSocket === oldSocket) {
      throw new Error("replacement socket was not created");
    }
    newSocket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-a",
    });
    newSocket.onSend = (frame: RpcFrame): void => {
      if (frame.method === "events.catchup") {
        newSocket.respond(
          frame.id,
          batch("epoch-a", 11, [
            delta(11, "New eleven", { epoch: "epoch-a" }),
          ]),
        );
      }
    };

    await client.catchUp(PROJECT_A, cursor("epoch-a", 10));
    const oldError = await oldFailure;
    expect(String(oldError)).toMatch(/reconnecting|generation|socket/i);

    const staleId = oldIds[0];
    if (staleId !== undefined) {
      oldSocket.respond(
        staleId,
        batch("epoch-a", 12, [
          delta(12, "Stale twelve", { epoch: "epoch-a" }),
        ]),
      );
    }
    oldSocket.notify("events.hello", {
      project_id: PROJECT_A,
      epoch: "epoch-stale",
    });
    oldSocket.notify("events.delta", delta(12, "Stale twelve", {
      epoch: "epoch-a",
    }));

    expect(store.cursor(PROJECT_A)).toEqual(cursor("epoch-a", 11));
    expect(store.list()[0]?.title).toBe("New eleven");
    expect(store.list()).toHaveLength(1);
  });
});
