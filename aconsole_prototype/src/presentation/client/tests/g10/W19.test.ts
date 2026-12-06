import { describe, expect, it } from "vitest";

import type { HandoffParams } from "../../src/contracts/command";
import type {
  SessionSnapshot,
  SnapshotEnvelope,
} from "../../src/contracts/snapshot";
import {
  parseWorktreeBusy,
  SessionPresenter,
  type HandoffRpc,
  WORKTREE_BUSY_CODE,
} from "../../src/presenters/session_presenter";
import { SessionStore } from "../../src/store/session_store";

const PROJECT = "prj_w19";
const SESSION = "ses_w19";
const OTHER_SESSION = "ses_w19_other";
const TAB_A = "tab_w19_a";
const TAB_B = "tab_w19_b";
const TAB_C = "tab_w19_c";

interface RpcCall {
  readonly method: "session.handoff";
  readonly params: HandoffParams;
}

type Reply =
  | { readonly kind: "resolve"; readonly value: unknown }
  | { readonly kind: "reject"; readonly error: unknown };

class FakeHandoffRpc implements HandoffRpc {
  readonly calls: RpcCall[] = [];

  private readonly replies: Reply[] = [];

  resolve(value: unknown): void {
    this.replies.push({ kind: "resolve", value });
  }

  reject(error: unknown): void {
    this.replies.push({ kind: "reject", error });
  }

  request(
    method: "session.handoff",
    params: HandoffParams,
  ): Promise<unknown> {
    this.calls.push({ method, params });
    const reply = this.replies.shift();
    if (reply === undefined) {
      return Promise.reject(new Error("fake RPC has no queued reply"));
    }
    if (reply.kind === "reject") {
      return Promise.reject(reply.error);
    }
    return Promise.resolve(reply.value);
  }
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
  readonly reject: (reason?: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function session(
  sessionId: string,
  title: string,
  writerTabId: string | null,
): SessionSnapshot {
  return {
    session_id: sessionId,
    project_id: PROJECT,
    title,
    status: "active",
    writer_tab_id: writerTabId,
  };
}

function snapshot(
  seq: number,
  writerTabId: string,
  otherWriterTabId: string = TAB_C,
): SnapshotEnvelope {
  return {
    epoch: "epoch-w19",
    snapshot: {
      seq,
      sessions: [
        session(SESSION, "Busy session", writerTabId),
        session(OTHER_SESSION, "Other session", otherWriterTabId),
      ],
      nodes: [],
    },
  };
}

function worktreeBusy(ownerTabId: string = TAB_A): Readonly<Record<string, unknown>> {
  return {
    code: WORKTREE_BUSY_CODE,
    message: `Worktree '/src/w19' is owned by tab '${ownerTabId}'`,
    data: {
      category: "domain",
      retryable: true,
      hint: "Execute session.handoff or spawn an isolated worker",
      details: {
        check: "writer",
        session_id: SESSION,
        owner_tab_id: ownerTabId,
        caller_tab_id: ownerTabId,
      },
    },
  };
}

function prepare(): {
  readonly store: SessionStore;
  readonly rpc: FakeHandoffRpc;
  readonly presenter: SessionPresenter;
} {
  const store = new SessionStore();
  expect(store.applySnapshot(snapshot(10, TAB_A)).accepted).toBe(true);
  store.selectSession(PROJECT, SESSION);
  const rpc = new FakeHandoffRpc();
  return { store, rpc, presenter: new SessionPresenter(rpc, store) };
}

describe("W19 handoff from the busy card", () => {
  it("sends exactly one command on a double click and applies the confirmed owner", async () => {
    const { store, rpc, presenter } = prepare();
    rpc.resolve({
      session_id: SESSION,
      project_id: PROJECT,
      writer_tab_id: TAB_B,
      status: "active",
    });

    const first = presenter.handoff(SESSION, TAB_B);
    const second = presenter.handoff(SESSION, TAB_B);

    expect(second).toBe(first);
    expect(rpc.calls).toHaveLength(1);
    expect(rpc.calls[0]).toEqual({
      method: "session.handoff",
      params: { session_id: SESSION, tab_id: TAB_B },
    });
    await first;
    await second;

    expect(rpc.calls).toHaveLength(1);
    expect(presenter.pending).toBe(false);
    expect(presenter.diagnostic).toBeNull();
    expect(store.activeSessionId).toBe(SESSION);
    expect(store.activeSession?.writerTabId).toBe(TAB_B);

    const fresh = store.applySnapshot(snapshot(11, TAB_B));
    expect(fresh).toMatchObject({
      accepted: true,
      status: "snapshot-applied",
      cursor: { epoch: "epoch-w19", seq: 11 },
    });
    expect(store.activeSession?.writerTabId).toBe(TAB_B);
  });

  it("parses a structured WORKTREE_BUSY and hands the busy session to tab B", async () => {
    const { store, rpc, presenter } = prepare();
    const busyError = worktreeBusy();

    const busy = parseWorktreeBusy(busyError);
    expect(busy).toMatchObject({
      sessionId: SESSION,
      ownerTabId: TAB_A,
      diagnostic: {
        code: WORKTREE_BUSY_CODE,
        sessionId: SESSION,
        ownerTabId: TAB_A,
        retryable: true,
      },
    });

    rpc.resolve({
      writer_tab_id: TAB_B,
      status: "active",
    });
    await presenter.handoffFromBusy(busyError, TAB_B);

    expect(rpc.calls).toEqual([
      {
        method: "session.handoff",
        params: { session_id: SESSION, tab_id: TAB_B },
      },
    ]);
    expect(store.activeSession?.writerTabId).toBe(TAB_B);

    expect(store.applySnapshot(snapshot(11, TAB_B)).accepted).toBe(true);
    expect(store.activeSession?.writerTabId).toBe(TAB_B);
  });

  it("applies an authoritative snapshot response to the current selection", async () => {
    const { store, rpc, presenter } = prepare();
    rpc.resolve(snapshot(11, TAB_B));

    await presenter.handoff(SESSION, TAB_B);

    expect(rpc.calls).toHaveLength(1);
    expect(store.activeSession?.writerTabId).toBe(TAB_B);
    expect(store.cursor()).toEqual({ epoch: "epoch-w19", seq: 11 });
  });

  it("does not let a delayed response change another selected session", async () => {
    const { store, rpc, presenter } = prepare();
    const answer = deferred<unknown>();
    rpc.resolve(answer.promise);

    const pending = presenter.handoff(SESSION, TAB_B);
    store.selectSession(PROJECT, OTHER_SESSION);
    answer.resolve({
      session_id: SESSION,
      project_id: PROJECT,
      writer_tab_id: TAB_B,
      status: "active",
    });
    await pending;

    expect(rpc.calls).toHaveLength(1);
    expect(store.activeSessionId).toBe(OTHER_SESSION);
    expect(store.activeSession?.writerTabId).toBe(TAB_C);
    expect(
      store.list().find((row) => row.sessionId === SESSION)?.writerTabId,
    ).toBe(TAB_A);
  });

  it("keeps owner A and exposes the refusal diagnostic when handoff fails", async () => {
    const { store, rpc, presenter } = prepare();
    const busyError = worktreeBusy();
    rpc.reject(busyError);

    await presenter.handoff(SESSION, TAB_B);

    expect(rpc.calls).toHaveLength(1);
    expect(store.activeSession?.writerTabId).toBe(TAB_A);
    expect(presenter.pending).toBe(false);
    expect(presenter.diagnostic).toMatchObject({
      code: WORKTREE_BUSY_CODE,
      sessionId: SESSION,
      ownerTabId: TAB_A,
      targetTabId: TAB_B,
    });
    expect(presenter.diagnosticMessage).toContain(TAB_A);
    expect(presenter.lastError).toBe(busyError);
    expect(presenter.busy).toMatchObject({
      sessionId: SESSION,
      ownerTabId: TAB_A,
    });

    expect(store.applySnapshot(snapshot(11, TAB_A)).accepted).toBe(true);
    expect(store.activeSession?.writerTabId).toBe(TAB_A);
  });

  it("rejects an invalid target tab before sending anything", () => {
    const { rpc, presenter } = prepare();

    expect(() => presenter.handoff(SESSION, "")).toThrow(TypeError);
    expect(() =>
      presenter.handoffFromBusy({ code: WORKTREE_BUSY_CODE }, TAB_B),
    ).toThrow(TypeError);
    expect(rpc.calls).toEqual([]);
  });
});
