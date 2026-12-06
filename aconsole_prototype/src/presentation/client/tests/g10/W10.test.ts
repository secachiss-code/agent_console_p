import { describe, expect, it } from "vitest";

import {
  PlanView,
  renderPlan,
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

  dispatch(type: string, target: FakeElement = this): Event {
    const event = {
      type,
      target,
      currentTarget: this,
      key: "",
      defaultPrevented: false,
      preventDefault(): void {
        this.defaultPrevented = true;
      },
    } as unknown as Event;
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
    return event;
  }

  dispatchKey(type: string, key: string, target: FakeElement = this): Event {
    const event = {
      type,
      key,
      target,
      currentTarget: this,
      defaultPrevented: false,
      preventDefault(): void {
        this.defaultPrevented = true;
      },
    } as unknown as Event;
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
    return event;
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

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) =>
    node.className.split(/\s+/).includes(name),
  );
}

function hasClass(element: FakeElement, name: string): boolean {
  return element.className.split(/\s+/).includes(name);
}

function planNodes(root: FakeElement): FakeElement[] {
  return descendants(root).filter((node) => hasClass(node, "plan-node"));
}

function planNode(root: FakeElement, nodeId: string): FakeElement | undefined {
  return planNodes(root).find((node) => node.dataset.nodeId === nodeId);
}

function column(root: FakeElement, status: string): FakeElement | undefined {
  return descendants(root).find(
    (node) => hasClass(node, "plan-column") && node.dataset.status === status,
  );
}

function edges(root: FakeElement): FakeElement[] {
  return descendants(root).filter((node) => hasClass(node, "plan-edge"));
}

function edge(
  root: FakeElement,
  src: string,
  dst: string,
  kind = "blocks",
): FakeElement | undefined {
  return edges(root).find(
    (item) =>
      item.dataset.srcNodeId === src &&
      item.dataset.dstNodeId === dst &&
      item.dataset.kind === kind,
  );
}

const PLAN: PlanSnapshot = {
  plan_id: "pl_w10",
  title: "W10 projection",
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
      node_id: "n_a",
      node_key: "L1-A",
      level: 1,
      status: "accepted",
      parent_node_id: "n_root",
      title: "Track A",
      accepted_commit_oid: "a".repeat(40),
      accepted_report_ref: "reports/L1-A.md",
      attempts_used: 4,
      max_attempts: 4,
    },
    {
      node_id: "n_a2",
      node_key: "L1-A2",
      level: 1,
      status: "pending",
      parent_node_id: "n_a",
      title: "After A",
    },
    {
      node_id: "n_b",
      node_key: "L1-B",
      level: 1,
      status: "superseded",
      parent_node_id: "n_root",
      superseded_by_node_id: "n_b1",
      title: "Track B",
      attempts_used: 4,
      max_attempts: 4,
    },
    {
      node_id: "n_b1",
      node_key: "L1-B1",
      level: 1,
      status: "pending",
      parent_node_id: "n_root",
      title: "Replacement B",
    },
    {
      node_id: "n_done",
      node_key: "L1-D",
      level: 1,
      status: "done",
      parent_node_id: "n_root",
      title: "Ordinary done",
    },
  ],
  edges: [
    { src_node_id: "n_root", dst_node_id: "n_a", kind: "blocks" },
    { src_node_id: "n_a", dst_node_id: "n_a2", kind: "blocks" },
    { src_node_id: "n_root", dst_node_id: "n_b", kind: "blocks" },
    { src_node_id: "n_root", dst_node_id: "n_done", kind: "blocks" },
  ],
};

describe("W10 plan tracks", () => {
  it("renders L0/L1 columns with accepted, done, and superseded kept apart", () => {
    const root = rootElement();
    renderPlan(PLAN, null, asRoot(root));

    const accepted = column(root, "accepted");
    const done = column(root, "done");
    const superseded = column(root, "superseded");
    expect(accepted).toBeDefined();
    expect(done).toBeDefined();
    expect(superseded).toBeDefined();
    expect(accepted!.dataset.count).toBe("1");
    expect(done!.dataset.count).toBe("2");
    expect(superseded!.dataset.count).toBe("1");

    expect(planNode(accepted!, "n_a")).toBeDefined();
    expect(planNode(done!, "n_a")).toBeUndefined();
    expect(planNode(done!, "n_done")).toBeDefined();
    expect(planNode(accepted!, "n_done")).toBeUndefined();
    expect(planNode(superseded!, "n_b")).toBeDefined();
    expect(planNode(done!, "n_root")).toBeDefined();

    const acceptedTracks = byClass(accepted!, "plan-track").map(
      (track) => track.dataset.level,
    );
    expect(acceptedTracks).toEqual(["0", "1"]);

    const acceptedCard = planNode(root, "n_a")!;
    const doneCard = planNode(root, "n_done")!;
    expect(hasClass(acceptedCard, "plan-node-accepted")).toBe(true);
    expect(hasClass(doneCard, "plan-node-done")).toBe(true);
    expect(acceptedCard.dataset.status).toBe("accepted");
    expect(doneCard.dataset.status).toBe("done");
    expect(acceptedCard.textContent).toContain("manual accepted");
    expect(acceptedCard.textContent).toContain("a".repeat(40));
    expect(acceptedCard.textContent).toContain("reports/L1-A.md");
    expect(doneCard.textContent).not.toContain("manual accepted");

    const supersededCard = planNode(root, "n_b")!;
    expect(supersededCard.textContent).toContain("superseded by L1-B1");
    const replacement = byClass(supersededCard, "plan-replacement-link")[0];
    expect(replacement).toBeDefined();
    expect(replacement!.dataset.replacementFor).toBe("n_b");
    expect(replacement!.dataset.replacementId).toBe("n_b1");
    expect(replacement!.dataset.replacementKey).toBe("L1-B1");

    const replacementEdge = edge(root, "n_b", "n_b1", "replaces");
    expect(replacementEdge).toBeDefined();
    expect(replacementEdge!.dataset.replacement).toBe("true");
    expect(replacementEdge!.textContent).toContain("L1-B → L1-B1");
  });

  it("highlights only the selected target branch and its graph edges", () => {
    const root = rootElement();
    renderPlan(PLAN, "n_a", asRoot(root));

    const target = planNode(root, "n_a")!;
    expect(hasClass(target, "focus-target")).toBe(true);
    expect(target.dataset.focus).toBe("true");
    expect(target.tabIndex).toBe(0);
    expect(planNode(root, "n_root")!.dataset.inFocus).toBe("true");
    expect(planNode(root, "n_a2")!.dataset.inFocus).toBe("true");
    expect(planNode(root, "n_b")!.dataset.inFocus).toBeUndefined();
    expect(planNode(root, "n_b1")!.dataset.inFocus).toBeUndefined();
    expect(hasClass(planNode(root, "n_b")!, "focus-branch")).toBe(false);

    expect(edge(root, "n_root", "n_a")!.dataset.inFocus).toBe("true");
    expect(edge(root, "n_a", "n_a2")!.dataset.inFocus).toBe("true");
    expect(edge(root, "n_root", "n_b")!.dataset.inFocus).toBeUndefined();

    const trace = byClass(root, "plan-focus-trace")[0]!;
    expect(byClass(trace, "plan-focus-step").map((step) => step.dataset.nodeId)).toEqual([
      "n_root",
      "n_a",
    ]);
    expect(byClass(trace, "plan-focus-target")[0]!.dataset.nodeId).toBe("n_a");
  });

  it("keeps focus by stable id when nodes and edges are reordered", () => {
    const root = rootElement();
    const view = new PlanView(asRoot(root));
    view.renderPlan(PLAN, "n_a");
    const before = planNodes(root).map(
      (node) => `${node.dataset.status}:${node.dataset.nodeKey}`,
    );

    const reordered: PlanSnapshot = {
      ...PLAN,
      nodes: [...PLAN.nodes].reverse(),
      edges: [...(PLAN.edges ?? [])].reverse(),
    };
    view.render(reordered);

    expect(view.focusedId).toBe("n_a");
    expect(hasClass(planNode(root, "n_a")!, "focus-target")).toBe(true);
    expect(planNode(root, "n_root")!.dataset.inFocus).toBe("true");
    expect(planNode(root, "n_a2")!.dataset.inFocus).toBe("true");
    expect(planNode(root, "n_b")!.dataset.inFocus).toBeUndefined();
    expect(planNodes(root).map(
      (node) => `${node.dataset.status}:${node.dataset.nodeKey}`,
    )).toEqual(before);

    view.renderPlan(PLAN, "L1-B");
    expect(view.focusedId).toBe("n_b");
    expect(hasClass(planNode(root, "n_b")!, "focus-target")).toBe(true);
    expect(planNode(root, "n_b1")!.dataset.inFocus).toBe("true");
    expect(edge(root, "n_b", "n_b1", "replaces")!.dataset.inFocus).toBe("true");
  });

  it("selects through the view and rejects an unknown focus without moving it", () => {
    const root = rootElement();
    const view = new PlanView(asRoot(root));
    view.render(PLAN, null);

    expect(planNodes(root).some((node) => hasClass(node, "focus-target"))).toBe(
      false,
    );

    const clickTarget = byClass(planNode(root, "n_a2")!, "plan-node-key")[0]!;
    root.dispatch("click", clickTarget);

    expect(view.focusedId).toBe("n_a2");
    expect(hasClass(planNode(root, "n_a2")!, "focus-target")).toBe(true);
    expect(planNode(root, "n_a")!.dataset.inFocus).toBe("true");
    expect(planNode(root, "n_b")!.dataset.inFocus).toBeUndefined();

    expect(view.select("missing")).toBe(false);
    expect(view.focusedId).toBe("n_a2");
    expect(hasClass(planNode(root, "n_a2")!, "focus-target")).toBe(true);

    const keyboardTarget = planNode(root, "n_done")!;
    const keyEvent = root.dispatchKey("keydown", "Enter", keyboardTarget);
    expect(keyEvent.defaultPrevented).toBe(true);
    expect(view.focusedId).toBe("n_done");
    expect(hasClass(planNode(root, "n_done")!, "focus-target")).toBe(true);
    expect(planNode(root, "n_a2")!.dataset.inFocus).toBeUndefined();

    const rejected = rootElement();
    renderPlan(PLAN, "missing", asRoot(rejected));
    expect(
      planNodes(rejected).some((node) => hasClass(node, "focus-target")),
    ).toBe(false);
    expect(byClass(rejected, "plan-focus-empty")).toHaveLength(1);
  });
});
