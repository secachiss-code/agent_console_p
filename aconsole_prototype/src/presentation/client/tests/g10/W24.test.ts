import { describe, expect, it } from "vitest";

import {
  ACCEPT_COMMIT_METHOD,
  SUPERSEDE_METHOD,
  PlanRecoveryPresenter,
  type RecoveryRpc,
} from "../../src/presenters/plan_recovery_presenter";
import {
  PlanView,
  type PlanEdgeLike,
  type PlanEdgeSnapshot,
  type PlanNodeSnapshot,
  type PlanSnapshot,
} from "../../src/views/plan_view";

type Listener = (event: Event) => void;

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  href = "";

  parentElement: FakeElement | null = null;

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
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
    this.append(...nodes);
  }

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
  }
}

class FakeDocument {
  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }
}

function rootElement(): FakeElement {
  return new FakeDocument().createElement("div");
}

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

function hasClass(element: FakeElement, name: string): boolean {
  return element.className.split(/\s+/).includes(name);
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) => hasClass(node, name));
}

function planNode(root: FakeElement, nodeId: string): FakeElement | undefined {
  return descendants(root).find(
    (node) => hasClass(node, "plan-node") && node.dataset.nodeId === nodeId,
  );
}

function edge(
  root: FakeElement,
  src: string,
  dst: string,
  kind = "blocks",
): FakeElement | undefined {
  return descendants(root).find(
    (node) =>
      hasClass(node, "plan-edge") &&
      node.dataset.srcNodeId === src &&
      node.dataset.dstNodeId === dst &&
      node.dataset.kind === kind,
  );
}

interface Call {
  readonly method: string;
  readonly params: Readonly<Record<string, unknown>>;
}

interface Waiter {
  readonly call: Call;
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason: unknown) => void;
}

const NODE_A = "n_a";
const NODE_B = "n_b";
const NODE_A_REPLACEMENT = "n_a1";
const NODE_B_REPLACEMENT = "n_b1";
const OID_A = "a".repeat(40);
const OID_B = "b".repeat(40);
const REPORT_A = "reports/L1-A.md";
const REPORT_B = "reports/L1-B.md";

function initialPlan(): PlanSnapshot {
  return {
    plan_id: "pl_w24",
    title: "W24 manual recovery",
    phase: "frozen",
    topology: { phase: "frozen" },
    nodes: [
      {
        node_id: "n_root",
        node_key: "L0-root",
        level: 0,
        status: "done",
        title: "Root",
      },
      {
        node_id: NODE_A,
        node_key: "L1-A",
        level: 1,
        status: "blocked",
        parent_node_id: "n_root",
        title: "Track A",
        attempts_used: 4,
        max_attempts: 4,
      },
      {
        node_id: NODE_B,
        node_key: "L1-B",
        level: 1,
        status: "blocked",
        parent_node_id: "n_root",
        title: "Track B",
        attempts_used: 4,
        max_attempts: 4,
      },
    ],
    edges: [
      { src_node_id: "n_root", dst_node_id: NODE_A, kind: "blocks" },
      { src_node_id: "n_root", dst_node_id: NODE_B, kind: "blocks" },
    ],
  };
}

function clonePlan(plan: PlanSnapshot): PlanSnapshot {
  return JSON.parse(JSON.stringify(plan)) as PlanSnapshot;
}

function nodeId(node: PlanNodeSnapshot): string {
  return node.node_id ?? node.nodeId ?? node.id ?? "";
}

function acceptedPlan(
  plan: PlanSnapshot,
  target: string,
  oid: string,
  report: string,
): PlanSnapshot {
  return {
    ...plan,
    nodes: plan.nodes.map((node) =>
      nodeId(node) === target
        ? {
            ...node,
            status: "accepted",
            accepted_commit_oid: oid,
            accepted_report_ref: report,
          }
        : node,
    ),
  };
}

function replacementKey(node: PlanNodeSnapshot, replacementId: string): string {
  const base = node.node_key ?? node.nodeKey ?? nodeId(node);
  return base === "L1-A"
    ? "L1-A1"
    : base === "L1-B"
      ? "L1-B1"
      : replacementId;
}

function supersededPlan(
  plan: PlanSnapshot,
  target: string,
  replacementId: string,
): PlanSnapshot {
  const old = plan.nodes.find((node) => nodeId(node) === target);
  const replacement: PlanNodeSnapshot = {
    node_id: replacementId,
    node_key:
      old === undefined
        ? replacementId
        : replacementKey(old, replacementId),
    level: old?.level ?? 1,
    status: "pending",
    parent_node_id: old?.parent_node_id ?? null,
    title: "Replacement",
  };
  const nodes = plan.nodes
    .map((node) =>
      nodeId(node) === target
        ? {
            ...node,
            status: "superseded",
            superseded_by_node_id: replacementId,
          }
        : node,
    )
    .concat(replacement);
  const edges: PlanEdgeLike[] = (plan.edges ?? []).map((item) => {
    if (Array.isArray(item)) {
      return [
        item[0] === target ? replacementId : item[0],
        item[1] === target ? replacementId : item[1],
      ] as const;
    }
    const edge = item as PlanEdgeSnapshot;
    return {
      ...edge,
      src_node_id:
        edge.src_node_id === target
          ? replacementId
          : edge.src_node_id,
      dst_node_id:
        edge.dst_node_id === target
          ? replacementId
          : edge.dst_node_id,
    };
  });
  return { ...plan, nodes, edges };
}

function receiptFor(call: Call): Readonly<Record<string, unknown>> {
  if (call.method === ACCEPT_COMMIT_METHOD) {
    return {
      status: "accepted",
      node_id: call.params["node_id"],
      commit_oid: call.params["commit_oid"],
      report_ref: call.params["report_ref"],
      attempts_used: 4,
      max_attempts: 4,
    };
  }
  return {
    status: "superseded",
    old_node_id: call.params["node_id"],
    new_node_id: call.params["replacement_node_id"],
    replacement_status: "pending",
    old_attempts_used: 4,
    new_attempts_used: 0,
  };
}

class FakeBackend implements RecoveryRpc {
  readonly calls: Call[] = [];

  snapshotReads = 0;

  failWith: unknown = null;

  defer = false;

  private plan: PlanSnapshot;

  private waiters: (Waiter | null)[] = [];

  constructor(plan: PlanSnapshot) {
    this.plan = plan;
  }

  get state(): PlanSnapshot {
    return clonePlan(this.plan);
  }

  async get(): Promise<unknown> {
    this.snapshotReads += 1;
    return clonePlan(this.plan);
  }

  request(
    method: string,
    params: Readonly<Record<string, unknown>> = {},
  ): Promise<unknown> {
    const call: Call = { method, params: { ...params } };
    this.calls.push(call);
    if (this.failWith !== null) {
      const error = this.failWith;
      this.failWith = null;
      return Promise.reject(error);
    }
    if (this.defer) {
      return new Promise<unknown>((resolve, reject) => {
        this.waiters.push({ call, resolve, reject });
      });
    }
    this.commit(call);
    return Promise.resolve(receiptFor(call));
  }

  resolveCall(index: number): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred call at ${index}`);
    }
    this.waiters[index] = null;
    this.commit(waiter.call);
    waiter.resolve(receiptFor(waiter.call));
  }

  rejectCall(index: number, error: unknown): void {
    const waiter = this.waiters[index];
    if (waiter === null || waiter === undefined) {
      throw new Error(`no deferred call at ${index}`);
    }
    this.waiters[index] = null;
    waiter.reject(error);
  }

  private commit(call: Call): void {
    if (call.method === ACCEPT_COMMIT_METHOD) {
      this.plan = acceptedPlan(
        this.plan,
        String(call.params["node_id"] ?? ""),
        String(call.params["commit_oid"] ?? ""),
        String(call.params["report_ref"] ?? ""),
      );
      return;
    }
    if (call.method === SUPERSEDE_METHOD) {
      this.plan = supersededPlan(
        this.plan,
        String(call.params["node_id"] ?? ""),
        String(call.params["replacement_node_id"] ?? ""),
      );
    }
  }
}

function setup(): {
  readonly root: FakeElement;
  readonly view: PlanView;
  readonly backend: FakeBackend;
  readonly presenter: PlanRecoveryPresenter;
} {
  const root = rootElement();
  const view = new PlanView(asRoot(root));
  const backend = new FakeBackend(initialPlan());
  const presenter = new PlanRecoveryPresenter({
    rpc: backend,
    snapshots: backend,
    plan: view,
  });
  view.renderPlan(backend.state, null);
  return { root, view, backend, presenter };
}

describe("W24 manual recovery for an exhausted node", () => {
  it("offers accepted and superseded only for a four-attempt blocked card", () => {
    const { presenter } = setup();

    const availability = presenter.availability(NODE_A);
    expect(availability).toMatchObject({
      found: true,
      status: "blocked",
      attemptsUsed: 4,
      maxAttempts: 4,
      exhausted: true,
      canAccept: true,
      canSupersede: true,
    });
    expect(availability.options.map((option) => option.outcome)).toEqual([
      "accepted",
      "superseded",
    ]);
    expect(availability.options.every((option) => option.enabled)).toBe(true);
    expect(availability.options[0]).toMatchObject({
      requiresCommitOid: true,
      requiresReportRef: true,
      requiresReplacementNodeId: false,
    });
    expect(availability.options[1]).toMatchObject({
      requiresCommitOid: false,
      requiresReportRef: false,
      requiresReplacementNodeId: true,
    });

    const resolved = presenter.availability({
      node_id: NODE_A,
      status: "accepted",
      attempts_used: 4,
      max_attempts: 4,
    });
    expect(resolved.options.every((option) => option.enabled)).toBe(false);
    expect(resolved.options[0]?.reason).toBe("already-resolved");
  });

  it("sends separate accepted and superseded commands and shows both statuses", async () => {
    const { root, presenter, backend } = setup();

    await presenter.recover(NODE_A, {
      outcome: "accepted",
      commitOid: OID_A,
      reportRef: REPORT_A,
    });

    expect(backend.calls).toEqual([
      {
        method: ACCEPT_COMMIT_METHOD,
        params: {
          node_id: NODE_A,
          commit_oid: OID_A,
          report_ref: REPORT_A,
        },
      },
    ]);
    expect(backend.snapshotReads).toBe(1);
    expect(presenter.statusOf(NODE_A)).toBe("accepted");
    expect(presenter.lastOutcome).toMatchObject({
      status: "accepted",
      nodeId: NODE_A,
      method: ACCEPT_COMMIT_METHOD,
      completed: true,
    });

    const acceptedCard = planNode(root, NODE_A)!;
    expect(acceptedCard.dataset.status).toBe("accepted");
    expect(acceptedCard.textContent).toContain("manual accepted");
    expect(acceptedCard.textContent).toContain(OID_A);
    expect(acceptedCard.textContent).toContain(REPORT_A);
    expect(acceptedCard.textContent).toContain("attempts 4/4");

    await presenter.recover(NODE_B, {
      outcome: "superseded",
      replacementNodeId: NODE_B_REPLACEMENT,
    });

    expect(backend.calls).toEqual([
      {
        method: ACCEPT_COMMIT_METHOD,
        params: {
          node_id: NODE_A,
          commit_oid: OID_A,
          report_ref: REPORT_A,
        },
      },
      {
        method: SUPERSEDE_METHOD,
        params: {
          node_id: NODE_B,
          replacement_node_id: NODE_B_REPLACEMENT,
        },
      },
    ]);
    expect(backend.calls[0]!.method).not.toBe(backend.calls[1]!.method);
    expect(backend.snapshotReads).toBe(2);
    expect(presenter.statusOf(NODE_A)).toBe("accepted");
    expect(presenter.statusOf(NODE_B)).toBe("superseded");
    expect(presenter.statusOf(NODE_B_REPLACEMENT)).toBe("pending");
    expect(presenter.lastOutcome).toMatchObject({
      status: "superseded",
      nodeId: NODE_B,
      method: SUPERSEDE_METHOD,
      completed: true,
    });

    const supersededCard = planNode(root, NODE_B)!;
    expect(supersededCard.dataset.status).toBe("superseded");
    expect(supersededCard.textContent).toContain("superseded by L1-B1");
    expect(planNode(root, NODE_B_REPLACEMENT)).toBeDefined();
    expect(edge(root, NODE_B, NODE_B_REPLACEMENT, "replaces")).toBeDefined();
    expect(planNode(root, NODE_A)!.dataset.status).toBe("accepted");
    expect(planNode(root, NODE_A)!.textContent).toContain(OID_A);
  });

  it("keeps the four stored attempts when the server refuses a command", async () => {
    const { root, presenter, backend } = setup();
    backend.failWith = {
      code: 2002,
      message: "attempt budget is not exhausted",
      data: { details: { reason: "attempts-remaining" } },
    };

    await presenter.recover(NODE_A, {
      outcome: "accepted",
      commitOid: OID_A,
      reportRef: REPORT_A,
    });

    expect(backend.calls).toHaveLength(1);
    expect(backend.snapshotReads).toBe(0);
    expect(presenter.lastOutcome).toMatchObject({
      status: "rejected",
      kind: "accepted",
      nodeId: NODE_A,
      reason: "attempts-remaining",
      completed: false,
    });
    expect(presenter.completed).toBe(false);
    expect(presenter.statusOf(NODE_A)).toBe("blocked");
    expect(presenter.attemptsOf(NODE_A)).toEqual({ used: 4, max: 4 });
    expect(planNode(root, NODE_A)!.dataset.status).toBe("blocked");
    expect(planNode(root, NODE_A)!.textContent).toContain("attempts 4/4");

    await presenter.recover(NODE_B, {
      outcome: "superseded",
      replacementNodeId: NODE_B_REPLACEMENT,
    });

    expect(presenter.statusOf(NODE_A)).toBe("blocked");
    expect(presenter.attemptsOf(NODE_A)).toEqual({ used: 4, max: 4 });
    expect(presenter.statusOf(NODE_B)).toBe("superseded");
  });

  it("rejects an incomplete choice before any RPC and keeps the history", async () => {
    const { presenter, backend } = setup();

    await expect(
      presenter.recover(NODE_A, {
        outcome: "accepted",
        commitOid: "",
        reportRef: REPORT_A,
      }),
    ).rejects.toThrow(TypeError);
    await expect(
      presenter.recover(NODE_B, {
        outcome: "superseded",
        replacementNodeId: "",
      }),
    ).rejects.toThrow(TypeError);

    expect(backend.calls).toEqual([]);
    expect(backend.snapshotReads).toBe(0);
    expect(presenter.attemptsOf(NODE_A)).toEqual({ used: 4, max: 4 });
    expect(presenter.attemptsOf(NODE_B)).toEqual({ used: 4, max: 4 });
  });

  it("ignores a late response for a card that a newer gesture replaced", async () => {
    const { root, presenter, backend } = setup();
    backend.defer = true;

    const oldAccepted = presenter.recover(NODE_A, {
      outcome: "accepted",
      commitOid: OID_A,
      reportRef: REPORT_A,
    });
    const newSuperseded = presenter.recover(NODE_A, {
      outcome: "superseded",
      replacementNodeId: NODE_A_REPLACEMENT,
    });

    expect(backend.calls.map((call) => call.method)).toEqual([
      ACCEPT_COMMIT_METHOD,
      SUPERSEDE_METHOD,
    ]);
    expect(presenter.pendingCount).toBe(1);
    expect(presenter.isPending(NODE_A)).toBe(true);

    backend.resolveCall(1);
    await newSuperseded;

    expect(backend.snapshotReads).toBe(1);
    expect(presenter.statusOf(NODE_A)).toBe("superseded");
    expect(presenter.lastOutcome).toMatchObject({
      status: "superseded",
      nodeId: NODE_A,
      completed: true,
    });
    expect(planNode(root, NODE_A)!.dataset.status).toBe("superseded");

    backend.resolveCall(0);
    await oldAccepted;

    expect(backend.snapshotReads).toBe(1);
    expect(presenter.statusOf(NODE_A)).toBe("superseded");
    expect(presenter.lastOutcome).toMatchObject({
      status: "superseded",
      nodeId: NODE_A,
      completed: true,
    });
    expect(presenter.outcomeFor(NODE_A)?.status).toBe("superseded");
    expect(presenter.completedFor(NODE_A)).toBe(true);
    expect(planNode(root, NODE_A)!.dataset.status).toBe("superseded");
    expect(planNode(root, NODE_A)!.textContent).toContain("superseded by L1-A1");
  });
});
