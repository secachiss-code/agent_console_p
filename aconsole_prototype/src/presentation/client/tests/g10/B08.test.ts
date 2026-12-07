import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  SessionSnapshot,
  SnapshotEnvelope,
} from "../../src/contracts/snapshot";
import { startClient } from "../../src/main";
import { SessionStore } from "../../src/store/session_store";

const PROJECT = "prj_b08";
const TOKEN = "token-b08";

type Listener = (event: Event) => void;

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  hidden = false;

  disabled = false;

  private ownText = "";

  private readonly listeners = new Map<string, Listener[]>();

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  get textContent(): string {
    return (
      this.ownText + this.children.map((child) => child.textContent).join("")
    );
  }

  set textContent(value: string) {
    this.ownText = String(value);
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    this.children.length = 0;
    this.children.push(...nodes);
  }

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = String(value);
  }

  click(): void {
    for (const listener of this.listeners.get("click") ?? []) {
      listener({ type: "click" } as Event);
    }
  }
}

class FakeDocument {
  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }
}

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

  static onOpen: ((socket: FakeWebSocket) => void) | null = null;

  static onFrame:
    | ((socket: FakeWebSocket, frame: RpcFrame) => void)
    | null = null;

  readyState = FakeWebSocket.OPEN;

  binaryType: BinaryType = "blob";

  readonly sent: string[] = [];

  onopen: ((event: Event) => void) | null = null;

  onmessage: ((event: MessageEvent) => void) | null = null;

  onclose: ((event: CloseEvent) => void) | null = null;

  onerror: ((event: Event) => void) | null = null;

  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this);
    queueMicrotask((): void => {
      if (this.readyState === FakeWebSocket.CLOSED) {
        return;
      }
      this.onopen?.({} as Event);
      FakeWebSocket.onOpen?.(this);
    });
  }

  send(data: string): void {
    this.sent.push(data);
    FakeWebSocket.onFrame?.(this, JSON.parse(data) as RpcFrame);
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

function session(sessionId: string, title: string): SessionSnapshot {
  return {
    session_id: sessionId,
    project_id: PROJECT,
    title,
    status: "active",
  };
}

class DaemonFixture {
  epoch = "epoch-1";

  seq = 1;

  sessions: readonly SessionSnapshot[] = [
    session("ses-alpha", "Alpha"),
    session("ses-beta", "Beta"),
  ];

  failSnapshot: unknown = null;

  snapshot(): SnapshotEnvelope {
    return {
      epoch: this.epoch,
      snapshot: {
        seq: this.seq,
        sessions: this.sessions,
        nodes: [],
      },
    };
  }

  handle(socket: FakeWebSocket, frame: RpcFrame): void {
    if (frame.method === "app.snapshot") {
      if (this.failSnapshot !== null) {
        socket.fail(frame.id, this.failSnapshot);
        return;
      }
      socket.respond(frame.id, this.snapshot());
      return;
    }
    if (frame.method === "events.catchup") {
      socket.respond(frame.id, {
        epoch: this.epoch,
        latest_seq: this.seq,
        events: [],
      });
    }
  }
}

function fakeRoot(): { document: FakeDocument; root: HTMLElement } {
  const document = new FakeDocument();
  return {
    document,
    root: document.createElement("div") as unknown as HTMLElement,
  };
}

let daemon: DaemonFixture;

beforeEach(() => {
  FakeWebSocket.instances = [];
  daemon = new DaemonFixture();
  FakeWebSocket.onOpen = (socket): void => {
    socket.notify("events.hello", {
      project_id: PROJECT,
      epoch: daemon.epoch,
    });
  };
  FakeWebSocket.onFrame = (socket, frame): void => {
    daemon.handle(socket, frame);
  };
  vi.stubGlobal("WebSocket", FakeWebSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("B08 start snapshot binding", () => {
  it("shows connecting immediately and fills the empty sidebar from the snapshot", async () => {
    const { root } = fakeRoot();
    const store = new SessionStore();
    const pending = startClient(root, {
      wsUrl: "ws://127.0.0.1:4321/ws",
      token: TOKEN,
      projectId: PROJECT,
      store,
    });

    expect(root.textContent).toContain("Connection: Connecting");

    const handle = await pending;
    const socket = FakeWebSocket.instances[0];
    if (socket === undefined) {
      throw new Error("client did not open a socket");
    }

    expect(handle.state).toBe("ready");
    expect(handle.connectionState).toBe("ready");
    expect(handle.error).toBeNull();
    expect(handle.client.state).toBe("open");
    expect(handle.store).toBe(store);
    expect(handle.store.list().map((row) => row.title)).toEqual([
      "Alpha",
      "Beta",
    ]);
    expect(handle.shell.store).toBe(handle.store);
    expect(root.textContent).toContain("Connection: Ready");
    expect(root.textContent).toContain("Alpha");
    expect(root.textContent).toContain("Beta");

    const url = new URL(socket.url);
    expect(url.protocol).toBe("ws:");
    expect(url.pathname).toBe("/ws");
    expect(url.searchParams.get("token")).toBe(TOKEN);
    expect(url.searchParams.get("project_id")).toBe(PROJECT);
    expect(socket.frames().map((frame) => frame.method)).toEqual([
      "app.snapshot",
      "events.catchup",
    ]);
    handle.dispose();
  });

  it("accepts an empty snapshot for an empty store instead of inventing rows", async () => {
    daemon.sessions = [];
    const { root } = fakeRoot();

    const handle = await startClient(root, {
      endpoint: { websocket_url: "ws://127.0.0.1:4321/ws" },
      token: TOKEN,
      project_id: PROJECT,
    });
    const socket = FakeWebSocket.instances[0];
    if (socket === undefined) {
      throw new Error("client did not open a socket");
    }

    expect(handle.state).toBe("ready");
    expect(handle.store.list()).toEqual([]);
    expect(root.textContent).toContain("No sessions");
    expect(socket.url).toContain(`token=${TOKEN}`);
    expect(socket.url).toContain(`project_id=${PROJECT}`);
    handle.dispose();
  });

  it("renders a refused connection in the UI and keeps the store empty", async () => {
    daemon.failSnapshot = {
      code: -32000,
      message: "project is not available",
    };
    const { root } = fakeRoot();

    const handle = await startClient(root, {
      url: "ws://127.0.0.1:4321/ws",
      token: TOKEN,
      project_id: PROJECT,
    });

    expect(handle.state).toBe("error");
    expect(handle.error).toContain("project is not available");
    expect(root.textContent).toContain("Connection: Error");
    expect(root.textContent).toContain("project is not available");
    expect(handle.store.list()).toEqual([]);
    expect(FakeWebSocket.instances).toHaveLength(1);
    handle.dispose();
  });

  it("renders a transport refusal before the handshake as an error", async () => {
    FakeWebSocket.onOpen = (socket): void => {
      socket.disconnect();
    };
    const { root } = fakeRoot();

    const handle = await startClient(root, {
      base_url: "http://127.0.0.1:4321",
      token: TOKEN,
      projectId: PROJECT,
    });

    expect(handle.state).toBe("error");
    expect(root.textContent).toContain("Connection: Error");
    expect(root.textContent).toMatch(
      /disconnected|not connected|connection failed/i,
    );
    expect(handle.store.list()).toEqual([]);
    handle.dispose();
  });

  it("reconnects through W05 and ignores the previous socket generation", async () => {
    const { root } = fakeRoot();
    const handle = await startClient(root, {
      wsUrl: "ws://127.0.0.1:4321/ws",
      token: TOKEN,
      projectId: PROJECT,
      reconnectDelayMs: 0,
    });
    const oldSocket = FakeWebSocket.instances[0];
    if (oldSocket === undefined) {
      throw new Error("client did not open the first socket");
    }
    expect(handle.store.list()[0]?.title).toBe("Alpha");

    daemon.epoch = "epoch-2";
    daemon.seq = 7;
    daemon.sessions = [session("ses-alpha", "Alpha updated"), session("ses-gamma", "Gamma")];
    oldSocket.disconnect();

    await vi.waitFor((): void => {
      expect(FakeWebSocket.instances).toHaveLength(2);
    });
    const newSocket = FakeWebSocket.instances[1];
    if (newSocket === undefined) {
      throw new Error("client did not open the replacement socket");
    }
    await vi.waitFor((): void => {
      expect(handle.state).toBe("ready");
    });

    expect(handle.store.cursor(PROJECT)).toEqual({
      epoch: "epoch-2",
      seq: 7,
    });
    expect(handle.store.list().map((row) => row.title)).toEqual([
      "Alpha updated",
      "Gamma",
    ]);
    expect(root.textContent).toContain("Alpha updated");
    expect(root.textContent).toContain("Gamma");

    oldSocket.emit({
      jsonrpc: "2.0",
      method: "events.hello",
      params: { project_id: PROJECT, epoch: "epoch-stale" },
    });
    oldSocket.emit({
      jsonrpc: "2.0",
      method: "events.delta",
      params: {
        seq: 8,
        event_type: "session.updated",
        body_json: JSON.stringify({
          project_id: PROJECT,
          epoch: "epoch-2",
          session_id: "ses-alpha",
          title: "Stale title",
        }),
      },
    });

    expect(handle.store.cursor(PROJECT)).toEqual({
      epoch: "epoch-2",
      seq: 7,
    });
    expect(handle.store.list().map((row) => row.title)).toEqual([
      "Alpha updated",
      "Gamma",
    ]);
    expect(root.textContent).not.toContain("Stale title");
    handle.dispose();
  });

  it("dispose removes listeners and closes the socket", async () => {
    const { root } = fakeRoot();
    const handle = await startClient(root, {
      wsUrl: "ws://127.0.0.1:4321/ws",
      token: TOKEN,
      projectId: PROJECT,
    });
    const socket = FakeWebSocket.instances[0];
    if (socket === undefined) {
      throw new Error("client did not open a socket");
    }

    handle.dispose();

    expect(socket.readyState).toBe(FakeWebSocket.CLOSED);
    expect(handle.state).toBe("disposed");
    expect(root.textContent).toBe("");

    const opened = FakeWebSocket.instances.length;
    handle.store.selectProject(PROJECT);
    await handle.reconnect();
    expect(FakeWebSocket.instances).toHaveLength(opened);
    expect(handle.state).toBe("disposed");
  });
});
