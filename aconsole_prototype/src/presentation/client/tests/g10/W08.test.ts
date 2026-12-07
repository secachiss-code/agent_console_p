import { describe, expect, it } from "vitest";

import {
  allowIsArmed,
  ApprovalOverlay,
  type ApprovalCard,
  type FocusHandle,
} from "../../src/views/approval_overlay";

type Listener = (event: FakeEvent) => void;

interface FakeEvent {
  readonly type: string;
  readonly target: FakeElement;
  readonly currentTarget: FakeElement;
  readonly key: string;
  readonly defaultPrevented: boolean;
  preventDefault(): void;
}

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  textContent = "";

  disabled = false;

  checked = false;

  type = "";

  tabIndex = -1;

  parentElement: FakeElement | null = null;

  private readonly listeners = new Map<string, Listener[]>();

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  append(...nodes: FakeElement[]): void {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }

  appendChild(node: FakeElement): void {
    this.append(node);
  }

  replaceChildren(...nodes: FakeElement[]): void {
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
    this.append(...nodes);
  }

  removeChild(node: FakeElement): void {
    const index = this.children.indexOf(node);
    if (index >= 0) {
      this.children.splice(index, 1);
      node.parentElement = null;
    }
  }

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
  }

  removeEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      return;
    }
    const index = listeners.indexOf(listener);
    if (index >= 0) {
      listeners.splice(index, 1);
    }
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = value;
  }

  getAttribute(name: string): string | null {
    return this.attributes[name] ?? null;
  }

  dispatch(
    type: string,
    options: { readonly key?: string } = {},
  ): FakeEvent {
    let defaultPrevented = false;
    const event: FakeEvent = {
      type,
      target: this,
      currentTarget: this,
      key: options.key ?? "",
      get defaultPrevented(): boolean {
        return defaultPrevented;
      },
      preventDefault(): void {
        defaultPrevented = true;
      },
    };
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
    return event;
  }
}

class FakeDocument {
  readonly body: FakeElement;

  activeElement: FakeElement | null = null;

  constructor() {
    this.body = new FakeElement("BODY", this);
  }

  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }

  querySelector(): FakeElement | null {
    return null;
  }
}

interface TimerTask {
  readonly id: number;
  readonly due: number;
  readonly handler: () => void;
}

class FakeClock {
  monotonic = 0;

  wall: number;

  private nextId = 1;

  private tasks: TimerTask[] = [];

  constructor(wall: number) {
    this.wall = wall;
  }

  readonly now = (): number => this.monotonic;

  readonly wallNow = (): number => this.wall;

  readonly setTimeout = (handler: () => void, delayMs: number): unknown => {
    const id = this.nextId;
    this.nextId += 1;
    this.tasks.push({
      id,
      due: this.monotonic + Math.max(0, delayMs),
      handler,
    });
    return id;
  };

  readonly clearTimeout = (handle: unknown): void => {
    this.tasks = this.tasks.filter((task) => task.id !== handle);
  };

  advance(ms: number): void {
    const start = this.monotonic;
    const startWall = this.wall;
    const target = start + ms;
    for (;;) {
      let nextIndex = -1;
      for (let index = 0; index < this.tasks.length; index += 1) {
        const task = this.tasks[index];
        if (task === undefined || task.due > target) {
          continue;
        }
        const best = this.tasks[nextIndex];
        if (best === undefined || task.due < best.due) {
          nextIndex = index;
        }
      }
      const task = this.tasks[nextIndex];
      if (task === undefined) {
        break;
      }
      this.tasks.splice(nextIndex, 1);
      this.monotonic = task.due;
      this.wall = startWall + (task.due - start);
      task.handler();
    }
    this.monotonic = target;
    this.wall = startWall + ms;
  }
}

class FakeFocus implements FocusHandle {
  focused = true;

  cols = 80;

  rows = 24;

  readonly focusCalls: Array<FocusOptions | undefined> = [];

  blurCalls = 0;

  focus(options?: FocusOptions): void {
    this.focused = true;
    this.focusCalls.push(options);
  }

  blur(): void {
    this.focused = false;
    this.blurCalls += 1;
  }

  isFocused(): boolean {
    return this.focused;
  }

  geometry(): { readonly cols: number; readonly rows: number } {
    return { cols: this.cols, rows: this.rows };
  }
}

interface RpcCall {
  readonly method: string;
  readonly params: Readonly<Record<string, unknown>>;
}

class FakeApprovalRpc {
  readonly calls: RpcCall[] = [];

  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown> {
    this.calls.push({ method, params });
    return Promise.resolve({ status: "ok" });
  }
}

const WALL_START = 1_700_000_000_000;
const HOLD_MS = 540_000;

function asRoot(element: FakeElement): HTMLElement {
  return element as unknown as HTMLElement;
}

function descendants(element: FakeElement): FakeElement[] {
  const found: FakeElement[] = [];
  for (const child of element.children) {
    found.push(child, ...descendants(child));
  }
  return found;
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) =>
    node.className.split(/\s+/).includes(name),
  );
}

function action(root: FakeElement, decision: string): FakeElement {
  const button = byClass(root, `approval-${decision}`)[0];
  if (button === undefined) {
    throw new Error(`missing ${decision} action`);
  }
  return button;
}

function card(
  id: string,
  nonce: string,
  options: {
    readonly expiresAtEpochMs?: number;
    readonly commandSummary?: string;
  } = {},
): ApprovalCard {
  return {
    approvalId: id,
    nonce,
    toolName: "Bash",
    commandSummary: options.commandSummary ?? `run ${id}`,
    riskTags: ["destructive"],
    expiresAtEpochMs: options.expiresAtEpochMs ?? WALL_START + HOLD_MS,
  };
}

function prepare(): {
  readonly document: FakeDocument;
  readonly root: FakeElement;
  readonly terminal: FakeElement;
  readonly clock: FakeClock;
  readonly rpc: FakeApprovalRpc;
  readonly focus: FakeFocus;
  readonly overlay: ApprovalOverlay;
} {
  const document = new FakeDocument();
  const terminal = document.createElement("div");
  const root = document.createElement("div");
  document.body.append(terminal);
  document.body.append(root);
  document.activeElement = terminal;

  const clock = new FakeClock(WALL_START);
  const rpc = new FakeApprovalRpc();
  const focus = new FakeFocus();
  const overlay = new ApprovalOverlay({
    root: asRoot(root),
    rpc,
    now: clock.now,
    wallNow: clock.wallNow,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
  });
  return { document, root, terminal, clock, rpc, focus, overlay };
}

describe("W08 approval overlay focus and arm delay", () => {
  it("keeps xterm focus and geometry while the card is shown", () => {
    const { document, root, terminal, rpc, focus, overlay } = prepare();

    overlay.showApproval(card("ap_w08", "nonce_w08"), focus);

    expect(byClass(root, "approval-overlay")).toHaveLength(1);
    expect(overlay.overlayElement?.dataset["approvalId"]).toBe("ap_w08");
    expect(overlay.overlayElement?.dataset["nonce"]).toBe("nonce_w08");
    expect(overlay.terminalGeometry).toEqual({ cols: 80, rows: 24 });
    expect(focus.focused).toBe(true);
    expect(focus.blurCalls).toBe(0);
    expect(focus.focusCalls).toHaveLength(0);
    expect(document.activeElement).toBe(terminal);
    expect(focus.cols).toBe(80);
    expect(focus.rows).toBe(24);
    expect(terminal.children).toHaveLength(0);
    expect(rpc.calls).toHaveLength(0);

    const allow = action(root, "allow");
    const deny = action(root, "deny");
    expect(allow.disabled).toBe(true);
    expect(deny.disabled).toBe(false);
    expect(overlay.isExpired).toBe(false);
  });

  it("blocks Allow at 499 ms and sends the card nonce at 500 ms", () => {
    const { root, clock, rpc, focus, overlay } = prepare();
    overlay.showApproval(card("ap_w08", "nonce_w08"), focus);
    const allow = action(root, "allow");

    clock.advance(499);
    expect(allow.disabled).toBe(true);
    allow.dispatch("click");
    overlay.allow();
    expect(rpc.calls).toHaveLength(0);

    clock.advance(1);
    expect(allow.disabled).toBe(false);
    allow.dispatch("click");

    expect(rpc.calls).toEqual([
      {
        method: "approval.decide",
        params: {
          approval_id: "ap_w08",
          decision: "allow",
          nonce: "nonce_w08",
        },
      },
    ]);
    expect(rpc.calls.some((call) => call.method === "pty.resize")).toBe(false);
    expect(focus.focused).toBe(true);
    expect(focus.cols).toBe(80);
    expect(focus.rows).toBe(24);
    expect(focus.focusCalls).toEqual([{ preventScroll: true }]);
    expect(overlay.overlayElement).toBeNull();
  });

  it("uses the same gate for Enter and Space keyboard activation", () => {
    const { root, clock, rpc, focus, overlay } = prepare();
    overlay.showApproval(card("ap_w08", "nonce_w08"), focus);
    const allow = action(root, "allow");

    clock.advance(499);
    const earlyEnter = allow.dispatch("keydown", { key: "Enter" });
    const earlySpace = allow.dispatch("keydown", { key: " " });
    expect(earlyEnter.defaultPrevented).toBe(true);
    expect(earlySpace.defaultPrevented).toBe(true);
    expect(rpc.calls).toHaveLength(0);

    clock.advance(1);
    allow.dispatch("keydown", { key: "Enter" });
    expect(rpc.calls).toEqual([
      {
        method: "approval.decide",
        params: {
          approval_id: "ap_w08",
          decision: "allow",
          nonce: "nonce_w08",
        },
      },
    ]);
    expect(focus.focusCalls).toEqual([{ preventScroll: true }]);
  });

  it("does not send a held pointer gesture after the nonce changes", () => {
    const { root, clock, rpc, focus, overlay } = prepare();
    overlay.showApproval(card("ap_shared", "nonce_old"), focus);
    clock.advance(500);
    const oldAllow = action(root, "allow");
    expect(oldAllow.disabled).toBe(false);

    oldAllow.dispatch("pointerdown");
    overlay.showApproval(card("ap_shared", "nonce_new"), focus);
    const newAllow = action(root, "allow");

    // A pointer released over the replacement must not become its gesture.
    newAllow.dispatch("click");
    oldAllow.dispatch("click");
    expect(rpc.calls).toHaveLength(0);

    clock.advance(499);
    newAllow.dispatch("pointerdown");
    newAllow.dispatch("click");
    expect(rpc.calls).toHaveLength(0);

    clock.advance(1);
    expect(newAllow.disabled).toBe(false);
    newAllow.dispatch("pointerdown");
    newAllow.dispatch("click");
    expect(rpc.calls).toEqual([
      {
        method: "approval.decide",
        params: {
          approval_id: "ap_shared",
          decision: "allow",
          nonce: "nonce_new",
        },
      },
    ]);
  });

  it("clears the old arm timer when another card replaces it", () => {
    const { root, clock, rpc, focus, overlay } = prepare();
    overlay.showApproval(card("ap_old", "nonce_old"), focus);
    clock.advance(400);
    overlay.showApproval(card("ap_new", "nonce_new"), focus);
    const replacementAllow = action(root, "allow");

    // The old timer was due at 500. It must not arm the replacement at 100 ms.
    clock.advance(100);
    expect(replacementAllow.disabled).toBe(true);
    replacementAllow.dispatch("pointerdown");
    replacementAllow.dispatch("click");
    expect(rpc.calls).toHaveLength(0);

    // 499 ms after the replacement appeared still blocks.
    clock.advance(399);
    expect(replacementAllow.disabled).toBe(true);

    clock.advance(1);
    expect(replacementAllow.disabled).toBe(false);
    replacementAllow.dispatch("pointerdown");
    replacementAllow.dispatch("click");
    expect(rpc.calls).toEqual([
      {
        method: "approval.decide",
        params: {
          approval_id: "ap_new",
          decision: "allow",
          nonce: "nonce_new",
        },
      },
    ]);
  });

  it("disables every action at the wall-clock deadline and sends no RPC", () => {
    const { root, clock, rpc, focus, overlay } = prepare();
    overlay.showApproval(
      card("ap_w08", "nonce_w08", {
        expiresAtEpochMs: WALL_START + 1_000,
      }),
      focus,
    );
    const allow = action(root, "allow");
    const deny = action(root, "deny");
    const release = action(root, "release");

    clock.advance(500);
    expect(allow.disabled).toBe(false);
    clock.advance(500);

    expect(allow.disabled).toBe(true);
    expect(deny.disabled).toBe(true);
    expect(release.disabled).toBe(true);
    allow.dispatch("click");
    deny.dispatch("click");
    release.dispatch("click");
    expect(rpc.calls).toHaveLength(0);
  });

  it("keeps the strict 499/500 predicate isolated in allowIsArmed", () => {
    expect(allowIsArmed("card", "card", 499, false)).toBe(false);
    expect(allowIsArmed("card", "card", 500, false)).toBe(true);
    expect(allowIsArmed("card", "other", 500, false)).toBe(false);
    expect(allowIsArmed("card", "card", 600, true)).toBe(false);
    expect(allowIsArmed("", "", 500, false)).toBe(false);
    expect(allowIsArmed("card", "card", Number.NaN, false)).toBe(false);
  });
});
