import { describe, expect, it } from "vitest";

import type {
  EventDelta,
  SessionSnapshot,
  SnapshotEnvelope,
} from "../../src/contracts/snapshot";
import { SessionStore } from "../../src/store/session_store";

const PROJECT_A = "prj_a";
const PROJECT_B = "prj_b";

function session(
  projectId: string,
  sessionId: string,
  title: string = sessionId,
  status = "active",
): SessionSnapshot {
  return {
    session_id: sessionId,
    project_id: projectId,
    title,
    status,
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
  eventType: string,
  body: Readonly<Record<string, unknown>> = {},
): EventDelta {
  return {
    seq,
    event_type: eventType,
    body_json: JSON.stringify(body),
  };
}

describe("W04 snapshot application", () => {
  it("keeps the active id and draft while replacing server rows", () => {
    const store = new SessionStore();

    expect(
      store.applySnapshot(
        snapshot("epoch-a", 10, [session(PROJECT_A, "s", "Old title")]),
      ),
    ).toMatchObject({
      accepted: true,
      status: "snapshot-applied",
      projectId: PROJECT_A,
      cursor: { epoch: "epoch-a", seq: 10 },
    });
    store.selectSession(PROJECT_A, "s");
    store.setDraft(PROJECT_A, "s", "local text");

    const outcome = store.applySnapshot(
      snapshot("epoch-a", 12, [
        session(PROJECT_A, "s", "New title"),
        session(PROJECT_A, "t", "Other"),
      ]),
    );

    expect(outcome).toMatchObject({
      accepted: true,
      status: "snapshot-applied",
      cursor: { epoch: "epoch-a", seq: 12 },
    });
    expect(store.activeSessionId).toBe("s");
    expect(store.activeSession?.title).toBe("New title");
    expect(store.getDraft(PROJECT_A, "s")).toBe("local text");
    expect(store.list().map((row) => row.sessionId)).toEqual(["s", "t"]);
  });

  it("drops seq 9, reports gap 13, applies seq 11 and accepts a new epoch at seq 0", () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-1", 10, [session(PROJECT_A, "s", "Ten")]),
    );
    store.selectSession(PROJECT_A, "s");
    store.setDraft(PROJECT_A, "s", "keep me");

    expect(
      store.applySnapshot(
        snapshot("epoch-1", 9, [session(PROJECT_A, "s", "Nine")]),
      ),
    ).toMatchObject({
      accepted: false,
      status: "stale-snapshot",
      cursor: { epoch: "epoch-1", seq: 10 },
    });
    expect(store.activeSession?.title).toBe("Ten");

    expect(
      store.applyDelta(
        delta(9, "session.updated", { session_id: "s", title: "Nine" }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "stale-delta",
      cursor: { epoch: "epoch-1", seq: 10 },
    });
    expect(store.activeSession?.title).toBe("Ten");

    expect(
      store.applyDelta(
        delta(13, "session.updated", { session_id: "s", title: "Thirteen" }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "gap",
      requiresResync: true,
      cursor: { epoch: "epoch-1", seq: 10 },
    });
    expect(store.activeSession?.title).toBe("Ten");

    expect(
      store.applyDelta(
        delta(11, "session.updated", { session_id: "s", title: "Eleven" }),
      ),
    ).toMatchObject({
      accepted: true,
      status: "delta-applied",
      cursor: { epoch: "epoch-1", seq: 11 },
    });
    expect(store.activeSession?.title).toBe("Eleven");
    expect(store.getDraft(PROJECT_A, "s")).toBe("keep me");

    expect(
      store.applySnapshot(
        snapshot("epoch-1", 10, [session(PROJECT_A, "s", "Stale snapshot")]),
      ),
    ).toMatchObject({
      accepted: false,
      status: "stale-snapshot",
      cursor: { epoch: "epoch-1", seq: 11 },
    });
    expect(store.activeSession?.title).toBe("Eleven");

    expect(
      store.applySnapshot(
        snapshot("epoch-2", 0, [session(PROJECT_A, "s", "Zero")]),
      ),
    ).toMatchObject({
      accepted: true,
      status: "snapshot-applied",
      cursor: { epoch: "epoch-2", seq: 0 },
    });
    expect(store.activeSessionId).toBe("s");
    expect(store.getDraft(PROJECT_A, "s")).toBe("keep me");

    expect(
      store.applySnapshot(
        snapshot("epoch-1", 12, [session(PROJECT_A, "s", "Retired")]),
      ),
    ).toMatchObject({
      accepted: false,
      status: "retired-snapshot",
      cursor: { epoch: "epoch-2", seq: 0 },
    });
    expect(store.activeSession?.title).toBe("Zero");

    expect(
      store.applyDelta(
        delta(1, "session.updated", {
          session_id: "s",
          title: "After new epoch",
        }),
      ),
    ).toMatchObject({
      accepted: true,
      status: "delta-applied",
      cursor: { epoch: "epoch-2", seq: 1 },
    });
    expect(store.activeSession?.title).toBe("After new epoch");
  });

  it("does not replay a duplicate delta", () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 0, [session(PROJECT_A, "s", "Original")]),
    );

    expect(
      store.applyDelta(
        delta(1, "session.updated", { session_id: "s", title: "First" }),
      ).accepted,
    ).toBe(true);
    expect(
      store.applyDelta(
        delta(1, "session.updated", { session_id: "s", title: "Duplicate" }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "duplicate-delta",
      cursor: { epoch: "epoch-a", seq: 1 },
    });
    expect(store.list()[0]?.title).toBe("First");

    expect(
      store.applyDelta(
        delta(2, "session.updated", { session_id: "s", title: "Second" }),
      ).accepted,
    ).toBe(true);
    expect(store.list()[0]?.title).toBe("Second");
  });

  it("requires a snapshot before the first delta and rejects a foreign project", () => {
    const store = new SessionStore();

    expect(
      store.applyDelta(
        delta(1, "session.updated", { session_id: "s", title: "Orphan" }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "snapshot-required",
      requiresResync: true,
      cursor: null,
      projectId: null,
    });
    expect(store.list()).toEqual([]);

    store.applySnapshot(
      snapshot("epoch-a", 5, [session(PROJECT_A, "s", "Local")]),
    );

    expect(
      store.applyDelta(
        delta(6, "session.updated", {
          project_id: PROJECT_B,
          session_id: "s",
          title: "Foreign",
        }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "project-mismatch",
      cursor: { epoch: "epoch-a", seq: 5 },
    });
    expect(store.list().map((row) => row.title)).toEqual(["Local"]);

    expect(
      store.applyDelta(
        delta(6, "session.updated", {
          epoch: "epoch-b",
          session_id: "s",
          title: "Wrong epoch",
        }),
      ),
    ).toMatchObject({
      accepted: false,
      status: "epoch-mismatch",
      requiresResync: true,
      cursor: { epoch: "epoch-a", seq: 5 },
    });
    expect(store.list()[0]?.title).toBe("Local");

    expect(
      store.applyDelta(
        delta(6, "session.updated", {
          project_id: PROJECT_A,
          session_id: "s",
          title: "Owned",
        }),
      ),
    ).toMatchObject({
      accepted: true,
      status: "delta-applied",
      cursor: { epoch: "epoch-a", seq: 6 },
    });
    expect(store.list()[0]?.title).toBe("Owned");
  });

  it("keeps drafts separate for colliding ids in different projects", () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 3, [session(PROJECT_A, "s", "A session")]),
    );
    store.selectSession(PROJECT_A, "s");
    store.setDraft(PROJECT_A, "s", "draft A");

    expect(
      store.applySnapshot(
        snapshot("epoch-b", 7, [session(PROJECT_B, "s", "B session")]),
      ).accepted,
    ).toBe(true);
    expect(store.activeProjectId).toBe(PROJECT_B);
    expect(store.activeSessionId).toBeNull();
    expect(store.getDraft(PROJECT_A, "s")).toBe("draft A");
    expect(store.getDraft(PROJECT_B, "s")).toBe("");
    expect(store.list().map((row) => row.projectId)).toEqual([PROJECT_B]);

    store.selectSession(PROJECT_B, "s");
    store.setDraft(PROJECT_B, "s", "draft B");
    expect(
      store.applyDelta(
        delta(8, "session.updated", {
          session_id: "s",
          title: "B updated",
        }),
      ),
    ).toMatchObject({
      accepted: true,
      status: "delta-applied",
      cursor: { epoch: "epoch-b", seq: 8 },
    });
    expect(store.activeSession?.title).toBe("B updated");
    expect(store.getDraft(PROJECT_B, "s")).toBe("draft B");
    expect(store.getDraft(PROJECT_A, "s")).toBe("draft A");

    expect(
      store.applySnapshot(
        snapshot("epoch-a", 4, [session(PROJECT_A, "s", "A refreshed")]),
      ).accepted,
    ).toBe(true);
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(store.activeSessionId).toBeNull();
    expect(store.activeSession).toBeNull();
    expect(store.list()[0]?.title).toBe("A refreshed");
    expect(store.getDraft(PROJECT_A, "s")).toBe("draft A");
    expect(store.getDraft(PROJECT_B, "s")).toBe("draft B");

    expect(store.cursor(PROJECT_A)).toEqual({ epoch: "epoch-a", seq: 4 });
    expect(store.cursor(PROJECT_B)).toEqual({ epoch: "epoch-b", seq: 8 });
  });

  it("clears a vanished active session but retains its stable draft", () => {
    const store = new SessionStore();
    store.applySnapshot(
      snapshot("epoch-a", 2, [
        session(PROJECT_A, "s", "S"),
        session(PROJECT_A, "t", "T"),
      ]),
    );
    store.selectSession(PROJECT_A, "s");
    store.setDraft(PROJECT_A, "s", "pending text");
    store.setDraft(PROJECT_A, "t", "other text");

    store.applySnapshot(
      snapshot("epoch-a", 3, [session(PROJECT_A, "t", "T")]),
    );
    expect(store.activeSessionId).toBeNull();
    expect(store.getDraft(PROJECT_A, "s")).toBe("pending text");
    expect(store.getDraft(PROJECT_A, "t")).toBe("other text");

    store.selectSession(PROJECT_A, "t");
    store.applyDelta(delta(4, "session.deleted", { session_id: "t" }));
    expect(store.activeSessionId).toBeNull();
    expect(store.list()).toEqual([]);
    expect(store.getDraft(PROJECT_A, "t")).toBe("other text");
  });

  it("retains the basic replace/list API", () => {
    const store = new SessionStore();
    store.replace([
      {
        sessionId: "s",
        projectId: PROJECT_A,
        title: "Manual",
        status: "active",
        writerTabId: null,
      },
    ]);

    expect(store.list().map((row) => row.title)).toEqual(["Manual"]);
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(store.cursor()).toBeNull();
  });
});
