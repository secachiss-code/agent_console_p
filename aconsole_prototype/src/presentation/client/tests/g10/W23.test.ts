import { describe, expect, it } from "vitest";

import type { SnapshotEnvelope } from "../../src/contracts/snapshot";
import {
  CREATE_SESSION_METHOD,
  CreateSessionPresenter,
  isDeletedSession,
  type CreateSessionForm,
  type CreateSessionParams,
  type CreateSessionRpc,
  type SessionRow,
} from "../../src/presenters/create_session_presenter";
import { SessionStore } from "../../src/store/session_store";

const PROJECT_A = "prj_w23_a";
const PROJECT_B = "prj_w23_b";
const PROFILE = "claude";
const OTHER_PROFILE = "codex";
const EXISTING = "ses_w23_existing";
const TITLE = "W23 created session";

interface CreateCall {
  readonly method: string;
  readonly params: CreateSessionParams;
}

interface Waiter {
  readonly call: CreateCall;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason?: unknown) => void;
}

interface RecordedRequest {
  readonly digest: string;
  readonly sessionId: string;
  readonly seq: number;
}

class FakeCreateBackend implements CreateSessionRpc {
  readonly calls: CreateCall[] = [];

  readonly rows: SessionRow[] = [
    {
      sessionId: EXISTING,
      projectId: PROJECT_A,
      title: "Existing",
      status: "active",
      writerTabId: null,
    },
  ];

  private readonly requests = new Map<string, RecordedRequest>();

  private readonly waiters: Array<Waiter | null> = [];

  private seq = 1;

  failNext: unknown = null;

  commitThenFail = false;

  defer = false;

  includeSnapshot = true;

  includeRow = true;

  request(
    method: string,
    params: Readonly<Record<string, unknown>>,
  ): Promise<unknown> {
    const call: CreateCall = {
      method,
      params: params as unknown as CreateSessionParams,
    };
    this.calls.push(call);
    if (this.failNext !== null) {
      const error = this.failNext;
      this.failNext = null;
      return Promise.reject(error);
    }
    if (this.defer) {
      return new Promise<unknown>((resolve, reject) => {
        this.waiters.push({ call, resolve, reject });
      });
    }
    try {
      return Promise.resolve(this.commit(call));
    } catch (error) {
      return Promise.reject(error);
    }
  }

  resolveCall(index: number): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred call at ${index}`);
    }
    this.waiters[index] = null;
    try {
      waiter.resolve(this.commit(waiter.call));
    } catch (error) {
      waiter.reject(error);
    }
  }

  sessionIds(): readonly string[] {
    return this.rows.map((row) => row.sessionId);
  }

  private commit(call: CreateCall): unknown {
    expect(call.method).toBe(CREATE_SESSION_METHOD);
    const params = call.params;
    expect(params.project_id).toBe(PROJECT_A);
    expect(params.request_id.length).toBeGreaterThan(0);
    expect(params.title).toBe(TITLE);
    expect(params.profile_id).toBe(PROFILE);

    const digest = `${params.title}\u0000${params.profile_id}`;
    const previous = this.requests.get(params.request_id);
    if (previous !== undefined) {
      if (previous.digest !== digest) {
        throw rpcError(2002, "request_id was already used with another payload");
      }
      const row = this.row(previous.sessionId);
      return this.answer(row, previous.seq);
    }

    const sessionId = `ses_w23_created_${this.requests.size + 1}`;
    const row: SessionRow = {
      sessionId,
      projectId: PROJECT_A,
      title: params.title,
      status: "active",
      writerTabId: null,
    };
    this.seq += 1;
    const record: RecordedRequest = {
      digest,
      sessionId,
      seq: this.seq,
    };
    this.requests.set(params.request_id, record);
    this.rows.push(row);
    const answer = this.answer(row, record.seq);
    if (this.commitThenFail) {
      this.commitThenFail = false;
      throw rpcError(503, "connection lost after commit");
    }
    return answer;
  }

  private answer(row: SessionRow, seq: number): unknown {
    return {
      ...(this.includeRow
        ? {
            ...row,
            session_id: row.sessionId,
            project_id: row.projectId,
          }
        : {}),
      ...(this.includeSnapshot
        ? { snapshot: this.envelope(seq) }
        : {}),
    };
  }

  private envelope(seq: number): SnapshotEnvelope {
    return {
      epoch: "epoch-w23",
      snapshot: {
        seq,
        nodes: [],
        sessions: this.rows.map((row) => ({
          session_id: row.sessionId,
          project_id: row.projectId ?? PROJECT_A,
          title: row.title,
          status: row.status ?? "active",
          writer_tab_id: row.writerTabId ?? null,
        })),
      },
    };
  }

  private row(sessionId: string): SessionRow {
    const row = this.rows.find((item) => item.sessionId === sessionId);
    if (row === undefined) {
      throw new Error(`missing row ${sessionId}`);
    }
    return row;
  }
}

class FakeForm implements CreateSessionForm {
  readonly errors: unknown[] = [];

  readonly created: SessionRow[] = [];

  constructor(
    readonly title: string,
    readonly profileId: string,
  ) {}

  showError(error: unknown): void {
    this.errors.push(error);
  }

  showCreated(row: SessionRow): void {
    this.created.push(row);
  }
}

interface ActivationCall {
  readonly projectId: string;
  readonly sessionId: string;
  readonly profileId: string;
}

class FakeWorkspace {
  readonly calls: ActivationCall[] = [];

  activeProjectId: string | null = null;

  activeSessionId: string | null = null;

  activeProfileId: string | null = null;

  activate(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Readonly<Record<string, unknown>> {
    this.calls.push({ projectId, sessionId, profileId });
    this.activeProjectId = projectId;
    this.activeSessionId = sessionId;
    this.activeProfileId = profileId;
    return {
      project_id: projectId,
      session_id: sessionId,
      profile_id: profileId,
      pty: { pty_id: `pty_${sessionId}` },
    };
  }
}

function rpcError(code: number, message: string): Readonly<Record<string, unknown>> {
  return {
    code,
    message,
    data: { details: { reason: "w23" } },
  };
}

function seededStore(): SessionStore {
  const store = new SessionStore();
  expect(
    store.applySnapshot({
      epoch: "epoch-w23",
      snapshot: {
        seq: 1,
        nodes: [],
        sessions: [
          {
            session_id: EXISTING,
            project_id: PROJECT_A,
            title: "Existing",
            status: "active",
          },
        ],
      },
    }).accepted,
  ).toBe(true);
  store.selectSession(PROJECT_A, EXISTING);
  store.setDraft(PROJECT_A, EXISTING, "keep this draft");
  return store;
}

interface Harness {
  readonly backend: FakeCreateBackend;
  readonly store: SessionStore;
  readonly workspace: FakeWorkspace;
  readonly form: FakeForm;
  readonly presenter: CreateSessionPresenter;
}

function setup(): Harness {
  const backend = new FakeCreateBackend();
  const store = seededStore();
  const workspace = new FakeWorkspace();
  const form = new FakeForm(TITLE, PROFILE);
  const presenter = new CreateSessionPresenter({
    rpc: backend,
    store,
    workspace,
    form,
    requestIdFactory: (() => {
      let next = 0;
      return (): string => {
        next += 1;
        return `req_w23_generated_${next}`;
      };
    })(),
  });
  return { backend, store, workspace, form, presenter };
}

function createdRows(store: SessionStore): readonly SessionRow[] {
  return store
    .list(PROJECT_A)
    .filter((row) => row.sessionId !== EXISTING);
}

describe("W23 delegate session creation to the server", () => {
  it("submits one request id twice and keeps one session plus the selected profile", async () => {
    const { backend, store, workspace, form, presenter } = setup();
    const request = {
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_same",
    };

    const first = await presenter.createSession(request);
    const second = await presenter.createSession(request);

    expect(backend.calls).toHaveLength(2);
    expect(backend.calls.map((call) => call.params.request_id)).toEqual([
      "req_w23_same",
      "req_w23_same",
    ]);
    expect(backend.calls.map((call) => call.params.title)).toEqual([
      TITLE,
      TITLE,
    ]);
    expect(backend.calls.map((call) => call.params.profile_id)).toEqual([
      PROFILE,
      PROFILE,
    ]);
    expect(first?.sessionId).toBe(second?.sessionId);
    expect(createdRows(store)).toHaveLength(1);
    expect(createdRows(store)[0]).toMatchObject({
      projectId: PROJECT_A,
      title: TITLE,
      status: "active",
    });
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(store.activeSessionId).toBe(first?.sessionId);
    expect(store.getDraft(PROJECT_A, EXISTING)).toBe("keep this draft");
    expect(workspace.calls).toEqual([
      {
        projectId: PROJECT_A,
        sessionId: first?.sessionId,
        profileId: PROFILE,
      },
    ]);
    expect(workspace.activeProfileId).toBe(PROFILE);
    expect(form.created).toHaveLength(1);
    expect(form.title).toBe(TITLE);
    expect(form.profileId).toBe(PROFILE);
    expect(presenter.lastOutcome).toMatchObject({
      status: "created",
      projectId: PROJECT_A,
      sessionId: first?.sessionId,
      profileId: PROFILE,
      requestId: "req_w23_same",
      stale: false,
    });
  });

  it("joins a concurrent double submit under one generated request id", async () => {
    const { backend, store, workspace, presenter } = setup();
    backend.defer = true;

    const first = presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
    });
    const second = presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
    });

    expect(presenter.pending).toBe(true);
    expect(presenter.pendingCount).toBe(1);
    expect(backend.calls).toHaveLength(1);
    const requestId = backend.calls[0]?.params.request_id;
    expect(requestId).toMatch(/^req_w23_generated_/);

    backend.resolveCall(0);
    const [left, right] = await Promise.all([first, second]);

    expect(left?.sessionId).toBe(right?.sessionId);
    expect(backend.calls).toHaveLength(1);
    expect(backend.calls[0]?.params.request_id).toBe(requestId);
    expect(createdRows(store)).toHaveLength(1);
    expect(store.list(PROJECT_A)).toHaveLength(2);
    expect(workspace.calls).toHaveLength(1);
    expect(workspace.calls[0]).toMatchObject({
      sessionId: left?.sessionId,
      profileId: PROFILE,
    });
    expect(presenter.pending).toBe(false);
    expect(presenter.lastOutcome?.requestId).toBe(requestId);
  });

  it("applies a committed row when the server omits the snapshot", async () => {
    const { backend, store, workspace, presenter } = setup();
    backend.includeSnapshot = false;

    const created = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_row",
    });

    expect(created).not.toBeNull();
    expect(createdRows(store)).toEqual([
      expect.objectContaining({
        sessionId: created?.sessionId,
        projectId: PROJECT_A,
        title: TITLE,
        status: "active",
      }),
    ]);
    expect(store.list(PROJECT_A).map((row) => row.sessionId)).toEqual([
      EXISTING,
      created?.sessionId,
    ]);
    expect(store.activeSessionId).toBe(created?.sessionId);
    expect(workspace.calls.at(-1)).toMatchObject({
      sessionId: created?.sessionId,
      profileId: PROFILE,
    });
  });

  it("selects the created row from a snapshot that also lists the old session", async () => {
    const { backend, store, workspace, presenter } = setup();
    backend.includeRow = false;

    const created = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_snapshot",
    });

    expect(created).toMatchObject({
      projectId: PROJECT_A,
      title: TITLE,
      status: "active",
    });
    expect(created?.sessionId).not.toBe(EXISTING);
    expect(createdRows(store)).toHaveLength(1);
    expect(store.activeSessionId).toBe(created?.sessionId);
    expect(workspace.calls.at(-1)).toMatchObject({
      sessionId: created?.sessionId,
      profileId: PROFILE,
    });
  });

  it("keeps the form and active session after refusal and retries with the same id", async () => {
    const { backend, store, workspace, form, presenter } = setup();
    const refusal = rpcError(2002, "request_id was already used");
    backend.failNext = refusal;

    const failed = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_retry",
    });

    expect(failed).toBeNull();
    expect(presenter.lastError).toBe(refusal);
    expect(presenter.lastOutcome).toMatchObject({
      status: "refused",
      projectId: PROJECT_A,
      profileId: PROFILE,
      requestId: "req_w23_retry",
      title: TITLE,
    });
    expect(form.title).toBe(TITLE);
    expect(form.profileId).toBe(PROFILE);
    expect(form.errors).toHaveLength(1);
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(store.activeSessionId).toBe(EXISTING);
    expect(store.list(PROJECT_A)).toHaveLength(1);
    expect(store.getDraft(PROJECT_A, EXISTING)).toBe("keep this draft");
    expect(workspace.calls).toEqual([]);

    const retried = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_retry",
    });

    expect(retried).not.toBeNull();
    expect(backend.calls.map((call) => call.params.request_id)).toEqual([
      "req_w23_retry",
      "req_w23_retry",
    ]);
    expect(createdRows(store)).toHaveLength(1);
    expect(store.activeSessionId).toBe(retried?.sessionId);
    expect(form.title).toBe(TITLE);
    expect(form.profileId).toBe(PROFILE);
  });

  it("reuses the request id after an uncertain reply and still stores one row", async () => {
    const { backend, store, presenter } = setup();
    backend.commitThenFail = true;

    const lost = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_uncertain",
    });

    expect(lost).toBeNull();
    expect(createdRows(store)).toHaveLength(0);
    expect(store.activeSessionId).toBe(EXISTING);

    const retried = await presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_uncertain",
    });

    expect(retried).not.toBeNull();
    expect(createdRows(store)).toHaveLength(1);
    expect(backend.sessionIds()).toEqual([EXISTING, retried?.sessionId]);
    expect(backend.calls.map((call) => call.params.request_id)).toEqual([
      "req_w23_uncertain",
      "req_w23_uncertain",
    ]);
  });

  it("starts a new request once the outcome of the previous one is known", () => {
    const presenter = new CreateSessionPresenter({
      rpc: { request: () => Promise.reject(new Error("unused")) },
    });
    const form = { projectId: PROJECT_A, title: "Same title", profileId: "claude" };
    const first = presenter.requestIdFor(form);
    expect(presenter.requestIdFor(form)).toBe(first);
    presenter.resetAttempt(form);
    expect(presenter.requestIdFor(form)).not.toBe(first);

    const refusal = { code: -32602, data: { details: { check: "session_deleted" } } };
    expect(isDeletedSession(refusal)).toBe(true);
    expect(isDeletedSession({ code: -32602, data: { details: { check: "profile" } } })).toBe(false);
    expect(isDeletedSession(new Error("WebSocket is not open"))).toBe(false);
    expect(isDeletedSession(null)).toBe(false);
  });

  it("does not activate a late answer after the project selection moved", async () => {
    const { backend, store, workspace, presenter } = setup();
    backend.defer = true;

    const pending = presenter.createSession({
      projectId: PROJECT_A,
      title: TITLE,
      profileId: PROFILE,
      requestId: "req_w23_stale",
    });
    expect(presenter.pending).toBe(true);

    expect(
      store.applySnapshot({
        epoch: "epoch-w23-b",
        snapshot: {
          seq: 1,
          nodes: [],
          sessions: [
            {
              session_id: "ses_w23_b",
              project_id: PROJECT_B,
              title: "Project B",
              status: "active",
            },
          ],
        },
      }).accepted,
    ).toBe(true);
    store.selectSession(PROJECT_B, "ses_w23_b");

    backend.resolveCall(0);
    const late = await pending;

    expect(late).not.toBeNull();
    expect(presenter.lastOutcome).toMatchObject({
      status: "stale",
      projectId: PROJECT_A,
      sessionId: late?.sessionId,
      stale: true,
    });
    expect(workspace.calls).toEqual([]);
    expect(store.activeProjectId).toBe(PROJECT_B);
    expect(store.activeSessionId).toBe("ses_w23_b");
    expect(createdRows(store)).toHaveLength(0);
  });

  it("rejects invalid ids before reserving a request id or sending I/O", async () => {
    const { backend, store, workspace, presenter } = setup();

    await expect(
      presenter.createSession({
        projectId: "",
        title: TITLE,
        profileId: PROFILE,
      }),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.createSession({
        projectId: PROJECT_A,
        title: "",
        profileId: PROFILE,
      }),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.createSession({
        projectId: PROJECT_A,
        title: TITLE,
        profileId: "",
      }),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.createSession({
        projectId: PROJECT_A,
        title: TITLE,
        profileId: PROFILE,
        requestId: "",
      }),
    ).rejects.toThrow(TypeError);

    expect(backend.calls).toEqual([]);
    expect(workspace.calls).toEqual([]);
    expect(store.list(PROJECT_A)).toHaveLength(1);
    expect(presenter.pending).toBe(false);
  });
});
