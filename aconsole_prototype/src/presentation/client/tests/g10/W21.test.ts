import { describe, expect, it } from "vitest";

import type { SnapshotEnvelope } from "../../src/contracts/snapshot";
import {
  WorkspacePresenter,
  type WorkspaceActivationPort,
  type WorkspacePtyBinding,
} from "../../src/presenters/workspace_presenter";
import { SessionStore } from "../../src/store/session_store";
import {
  ShellView,
  type ShellTerminal,
  type WorkspaceKey,
} from "../../src/views/shell_view";

const PROJECT_A = "prj_w21_a";
const PROJECT_B = "prj_w21_b";
const SHARED_SESSION = "ses_w21_shared";
const PROFILE_A = "claude";
const PROFILE_B = "codex";
const PTY_A = "11111111-1111-4111-8111-111111111111";
const PTY_B = "22222222-2222-4222-8222-222222222222";
const PID_A = 4101;
const PID_B = 4201;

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
    return this.ownText + this.children.map((child) => child.textContent).join("");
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

function asRoot(element: FakeElement): HTMLElement {
  return element as unknown as HTMLElement;
}

class FakeTerminal implements ShellTerminal {
  readonly writes: Array<string | Uint8Array> = [];

  activePtyId: string | null = null;

  binding: WorkspacePtyBinding | null = null;

  disposed = false;

  constructor(
    readonly host: HTMLElement,
    readonly workspace: WorkspaceKey,
  ) {}

  bindPty(ptyId: string | null, binding: WorkspacePtyBinding): void {
    this.activePtyId = ptyId;
    this.binding = binding;
  }

  write(data: string | Uint8Array): void {
    this.writes.push(data);
  }

  dispose(): void {
    this.disposed = true;
  }
}

class FakeSubscription {
  unsubscribed = 0;

  unsubscribe(): void {
    this.unsubscribed += 1;
  }
}

interface ActivationCall {
  readonly projectId: string;
  readonly sessionId: string;
  readonly profileId: string;
  readonly subscription: FakeSubscription;
}

interface Waiter {
  readonly call: ActivationCall;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason?: unknown) => void;
}

class FakeActivation implements WorkspaceActivationPort {
  readonly calls: ActivationCall[] = [];

  readonly subscriptions: FakeSubscription[] = [];

  private readonly waiters: Array<Waiter | null> = [];

  private readonly sequences = new Map<string, number>();

  deferNext = false;

  failNext: unknown = null;

  mismatchedProject: string | null = null;

  activate(
    projectId: string,
    sessionId: string,
    profileId: string,
  ): Promise<unknown> {
    const subscription = new FakeSubscription();
    this.subscriptions.push(subscription);
    const call: ActivationCall = {
      projectId,
      sessionId,
      profileId,
      subscription,
    };
    this.calls.push(call);
    if (this.failNext !== null) {
      const error = this.failNext;
      this.failNext = null;
      return Promise.reject(error);
    }
    if (this.deferNext) {
      this.deferNext = false;
      return new Promise<unknown>((resolve, reject) => {
        this.waiters.push({ call, resolve, reject });
      });
    }
    return Promise.resolve(this.answer(call));
  }

  resolveCall(index: number): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred activation at ${index}`);
    }
    this.waiters[index] = null;
    waiter.resolve(this.answer(waiter.call));
  }

  rejectCall(index: number, error: unknown): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred activation at ${index}`);
    }
    this.waiters[index] = null;
    waiter.reject(error);
  }

  private answer(call: ActivationCall): Readonly<Record<string, unknown>> {
    const sequence = (this.sequences.get(call.projectId) ?? 1) + 1;
    this.sequences.set(call.projectId, sequence);
    const snapshot: SnapshotEnvelope = {
      epoch: `epoch-${call.projectId}`,
      snapshot: {
        seq: sequence,
        nodes: [],
        sessions: [
          {
            session_id: call.sessionId,
            project_id: this.mismatchedProject ?? call.projectId,
            title: `${call.projectId}/${call.sessionId}`,
            status: "active",
          },
        ],
      },
    };
    const isA = call.projectId === PROJECT_A;
    return {
      project_id: call.projectId,
      session_id: call.sessionId,
      profile_id: call.profileId,
      feature: call.profileId,
      snapshot,
      pty: {
        pty_id: isA ? PTY_A : PTY_B,
        pid: isA ? PID_A : PID_B,
      },
      subscription: call.subscription,
    };
  }
}

interface Harness {
  readonly document: FakeDocument;
  readonly root: FakeElement;
  readonly store: SessionStore;
  readonly shell: ShellView;
  readonly backend: FakeActivation;
  readonly presenter: WorkspacePresenter;
  readonly terminals: FakeTerminal[];
  readonly bindings: Array<{
    readonly binding: WorkspacePtyBinding;
    readonly workspace: WorkspaceKey;
  }>;
}

function snapshot(
  projectId: string,
  sessionId: string,
  seq: number,
): SnapshotEnvelope {
  return {
    epoch: `epoch-${projectId}`,
    snapshot: {
      seq,
      nodes: [],
      sessions: [
        {
          session_id: sessionId,
          project_id: projectId,
          title: `${projectId}/${sessionId}`,
          status: "active",
        },
      ],
    },
  };
}

function seededStore(): SessionStore {
  const store = new SessionStore();
  expect(
    store.applySnapshot(snapshot(PROJECT_A, SHARED_SESSION, 1)).accepted,
  ).toBe(true);
  expect(
    store.applySnapshot(snapshot(PROJECT_B, SHARED_SESSION, 1)).accepted,
  ).toBe(true);
  return store;
}

function setup(): Harness {
  const document = new FakeDocument();
  const root = document.createElement("div");
  const store = seededStore();
  const terminals: FakeTerminal[] = [];
  const shell = new ShellView(asRoot(root), {
    store,
    createTerminal: (host, workspace) => {
      const terminal = new FakeTerminal(host, workspace);
      terminals.push(terminal);
      return terminal;
    },
  });
  const backend = new FakeActivation();
  const bindings: Harness["bindings"][number][] = [];
  const presenter = new WorkspacePresenter({
    store,
    shell,
    activation: backend,
    bindPty: (binding, workspace) => {
      bindings.push({
        binding: { ...binding },
        workspace: { ...workspace },
      });
    },
  });
  return {
    document,
    root,
    store,
    shell,
    backend,
    presenter,
    terminals,
    bindings,
  };
}

function currentTerminal(harness: Harness): FakeTerminal | undefined {
  return harness.terminals.at(-1);
}

describe("W21 open the selected session from the sidebar", () => {
  it("binds each project to its own PTY and restores drafts by stable id", async () => {
    const harness = setup();
    const { backend, presenter, shell, store, terminals, bindings } = harness;

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);

    expect(backend.calls.map((call) => call.projectId)).toEqual([PROJECT_A]);
    expect(backend.calls[0]?.profileId).toBe(PROFILE_A);
    expect(presenter.selectionGeneration).toBe(1);
    expect(presenter.activeWorkspace).toEqual({
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
    });
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(store.activeSessionId).toBe(SHARED_SESSION);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
    });
    expect(presenter.activePtyId).toBe(PTY_A);
    expect(presenter.activePid).toBe(PID_A);
    expect(currentTerminal(harness)?.workspace).toEqual({
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_A);
    expect(bindings.at(-1)).toMatchObject({
      workspace: { projectId: PROJECT_A, sessionId: SHARED_SESSION },
      binding: { ptyId: PTY_A, pid: PID_A, profileId: PROFILE_A },
    });
    expect(presenter.lastOutcome).toMatchObject({
      status: "activated",
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
      ptyId: PTY_A,
      pid: PID_A,
    });

    shell.setDraft("draft A");
    expect(presenter.getDraft(PROJECT_A, SHARED_SESSION)).toBe("draft A");

    await presenter.activate(PROJECT_B, SHARED_SESSION, PROFILE_B);

    expect(presenter.selectionGeneration).toBe(2);
    expect(presenter.activeProjectId).toBe(PROJECT_B);
    expect(presenter.activeSessionId).toBe(SHARED_SESSION);
    expect(presenter.activeProfileId).toBe(PROFILE_B);
    expect(presenter.activePtyId).toBe(PTY_B);
    expect(presenter.activePid).toBe(PID_B);
    expect(store.activeProjectId).toBe(PROJECT_B);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_B,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)?.workspace).toEqual({
      projectId: PROJECT_B,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_B);
    expect(terminals[0]?.disposed).toBe(true);
    expect(backend.subscriptions[0]?.unsubscribed).toBe(1);

    shell.setDraft("draft B");
    expect(presenter.getDraft(PROJECT_A, SHARED_SESSION)).toBe("draft A");
    expect(presenter.getDraft(PROJECT_B, SHARED_SESSION)).toBe("draft B");

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);

    expect(presenter.selectionGeneration).toBe(3);
    expect(presenter.activeProjectId).toBe(PROJECT_A);
    expect(presenter.activeSessionId).toBe(SHARED_SESSION);
    expect(presenter.activePtyId).toBe(PTY_A);
    expect(presenter.activePid).toBe(PID_A);
    expect(presenter.draft).toBe("draft A");
    expect(shell.draft).toBe("draft A");
    expect(store.getDraft(PROJECT_B, SHARED_SESSION)).toBe("draft B");
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_A);
    expect(backend.subscriptions[1]?.unsubscribed).toBe(1);
  });

  it("keeps B active when B answers before the older A request", async () => {
    const harness = setup();
    const { backend, presenter, shell, terminals, store } = harness;

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);
    shell.setDraft("draft A");
    const terminalA = currentTerminal(harness);
    expect(terminalA?.activePtyId).toBe(PTY_A);

    backend.deferNext = true;
    const olderA = presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);
    backend.deferNext = true;
    const newerB = presenter.activate(PROJECT_B, SHARED_SESSION, PROFILE_B);

    expect(backend.calls).toHaveLength(3);
    expect(presenter.pendingCount).toBe(2);

    backend.resolveCall(1);
    await newerB;

    expect(presenter.activeProjectId).toBe(PROJECT_B);
    expect(presenter.activePtyId).toBe(PTY_B);
    expect(store.activeProjectId).toBe(PROJECT_B);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_B,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_B);
    expect(backend.subscriptions[0]?.unsubscribed).toBe(1);
    expect(backend.subscriptions[2]?.unsubscribed).toBe(0);

    backend.resolveCall(0);
    await olderA;

    expect(presenter.activeProjectId).toBe(PROJECT_B);
    expect(presenter.activeSessionId).toBe(SHARED_SESSION);
    expect(presenter.activePtyId).toBe(PTY_B);
    expect(presenter.activePid).toBe(PID_B);
    expect(presenter.ignoredResponses).toBe(1);
    expect(store.activeProjectId).toBe(PROJECT_B);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_B,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_B);
    expect(terminals.at(-2)?.disposed).toBe(true);
    expect(backend.subscriptions[1]?.unsubscribed).toBe(1);
    expect(backend.subscriptions[2]?.unsubscribed).toBe(0);

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);

    expect(presenter.activeProjectId).toBe(PROJECT_A);
    expect(presenter.activePtyId).toBe(PTY_A);
    expect(presenter.activePid).toBe(PID_A);
    expect(presenter.draft).toBe("draft A");
    expect(backend.subscriptions[2]?.unsubscribed).toBe(1);
  });

  it("keeps the previous confirmed workspace when the next activation fails", async () => {
    const harness = setup();
    const { backend, presenter, shell, store } = harness;
    const refusal = {
      code: 2005,
      message: "profile is unavailable",
      data: { details: { reason: "profile-unavailable" } },
    };

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);
    shell.setDraft("draft A");
    const terminalA = currentTerminal(harness);
    backend.failNext = refusal;

    await presenter.activate(PROJECT_B, SHARED_SESSION, PROFILE_B);

    expect(presenter.activeProjectId).toBe(PROJECT_A);
    expect(presenter.activeSessionId).toBe(SHARED_SESSION);
    expect(presenter.activeProfileId).toBe(PROFILE_A);
    expect(presenter.activePtyId).toBe(PTY_A);
    expect(presenter.activePid).toBe(PID_A);
    expect(presenter.lastError).toBe(refusal);
    expect(presenter.lastOutcome).toMatchObject({
      status: "refused",
      projectId: PROJECT_B,
      sessionId: SHARED_SESSION,
    });
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
    });
    expect(currentTerminal(harness)).toBe(terminalA);
    expect(currentTerminal(harness)?.activePtyId).toBe(PTY_A);
    expect(presenter.draft).toBe("draft A");
  });

  it("refuses a foreign snapshot without replacing the confirmed context", async () => {
    const harness = setup();
    const { backend, presenter, store, shell } = harness;

    await presenter.activate(PROJECT_A, SHARED_SESSION, PROFILE_A);
    shell.setDraft("draft A");
    backend.mismatchedProject = PROJECT_A;

    await presenter.activate(PROJECT_B, SHARED_SESSION, PROFILE_B);

    expect(presenter.activeProjectId).toBe(PROJECT_A);
    expect(presenter.activePtyId).toBe(PTY_A);
    expect(presenter.lastOutcome).toMatchObject({
      status: "refused",
      projectId: PROJECT_B,
    });
    expect(store.activeProjectId).toBe(PROJECT_A);
    expect(shell.workspace).toEqual({
      projectId: PROJECT_A,
      sessionId: SHARED_SESSION,
    });
    expect(backend.subscriptions[1]?.unsubscribed).toBe(1);
    expect(presenter.draft).toBe("draft A");
  });

  it("rejects empty identifiers before changing the generation or sending I/O", async () => {
    const { backend, presenter } = setup();

    await expect(
      presenter.activate("", SHARED_SESSION, PROFILE_A),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.activate(PROJECT_A, "", PROFILE_A),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.activate(PROJECT_A, SHARED_SESSION, ""),
    ).rejects.toThrow(TypeError);

    expect(presenter.selectionGeneration).toBe(0);
    expect(presenter.pending).toBe(false);
    expect(backend.calls).toEqual([]);
  });
});
