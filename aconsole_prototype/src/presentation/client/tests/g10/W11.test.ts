import { describe, expect, it } from "vitest";

import {
  DiffView,
  renderDiff,
  selectDiff,
  showDiff,
  type CheckpointDiff,
  type DiffSelection,
} from "../../src/views/diff_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  private ownText = "";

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

function byTag(element: FakeElement, tag: string): FakeElement[] {
  return descendants(element).filter(
    (node) => node.tagName === tag.toUpperCase(),
  );
}

const REF_A = "refs/aconsole/checkpoints/cp_a";
const REF_B = "refs/aconsole/checkpoints/cp_b";

const DIFF_A = [
  "diff --git a/src/a.ts b/src/a.ts",
  "--- a/src/a.ts",
  "+++ b/src/a.ts",
  "@@ -1 +1 @@",
  "-old checkpoint A",
  "+new checkpoint A",
].join("\n");

const DIFF_B = [
  "diff --git a/docs/b.md b/docs/b.md",
  "--- a/docs/b.md",
  "+++ b/docs/b.md",
  "@@ -0,0 +1 @@",
  "+checkpoint B only",
].join("\n");

function diffA(overrides: Partial<CheckpointDiff> = {}): CheckpointDiff {
  return {
    checkpoint_id: "cp_a",
    checkpoint_ref: REF_A,
    diff: DIFF_A,
    ...overrides,
  };
}

function diffB(overrides: Partial<CheckpointDiff> = {}): CheckpointDiff {
  return {
    checkpointId: "cp_b",
    checkpointRef: REF_B,
    diff: DIFF_B,
    paths: ["docs/b.md"],
    ...overrides,
  };
}

describe("W11 one checkpoint diff", () => {
  it("renders the second checkpoint with its id, exact ref, paths, and added line", () => {
    const root = rootElement();
    const view = new DiffView(asRoot(root));

    const first = view.select("cp_a", REF_A);
    expect(first).toMatchObject({ checkpointId: "cp_a", generation: 1 });
    expect(view.showDiff(first, diffA())).toBe(true);

    const second = view.select("cp_b", REF_B);
    expect(second).toMatchObject({ checkpointId: "cp_b", generation: 2 });
    expect(view.showDiff(second, diffB())).toBe(true);

    const section = byClass(root, "diff-view")[0]!;
    expect(section.dataset.checkpointId).toBe("cp_b");
    expect(section.dataset.checkpointRef).toBe(REF_B);
    expect(section.dataset.generation).toBe("2");

    expect(byClass(root, "diff-checkpoint-id")[0]!.textContent).toBe("cp_b");
    expect(byClass(root, "diff-ref")[0]!.textContent).toBe(REF_B);
    expect(byClass(root, "diff-path").map((path) => path.textContent)).toEqual([
      "docs/b.md",
    ]);
    expect(byClass(root, "diff-text")[0]!.textContent).toBe(DIFF_B);
    expect(root.textContent).toContain("+checkpoint B only");
    expect(root.textContent).not.toContain("new checkpoint A");
    expect(root.textContent).not.toContain("cp_a");

    expect(view.selectedCheckpointId).toBe("cp_b");
    expect(view.selectedId).toBe("cp_b");
    expect(view.displayedCheckpointId).toBe("cp_b");
    expect(view.displayedRef).toBe(REF_B);
    expect(view.diff).toBe(DIFF_B);
    expect(view.ref).toBe(REF_B);
    expect(view.snapshot?.checkpointId).toBe("cp_b");
    expect(view.lastRefusal).toBeNull();
  });

  it("keeps B when the late A response arrives after two outstanding requests", () => {
    const root = rootElement();
    const view = new DiffView(asRoot(root));

    const requestA = view.select("cp_a", REF_A);
    const requestB = view.select("cp_b", REF_B);

    expect(view.showDiff(requestB, diffB())).toBe(true);
    const acceptedChild = root.children[0];
    expect(acceptedChild).toBeDefined();

    expect(view.showDiff(requestA, diffA())).toBe(false);
    expect(view.lastRefusal).toBe("stale-selection");
    expect(root.children[0]).toBe(acceptedChild);

    expect(view.displayedCheckpointId).toBe("cp_b");
    expect(view.selectedCheckpointId).toBe("cp_b");
    expect(view.diff).toBe(DIFF_B);
    expect(root.textContent).toContain("+checkpoint B only");
    expect(root.textContent).not.toContain("new checkpoint A");
    expect(root.textContent).not.toContain("cp_a");
  });

  it("also keeps B when the same generation names another checkpoint", () => {
    const root = rootElement();
    const view = new DiffView(asRoot(root));
    view.select("cp_b", REF_B);

    const forged: DiffSelection = { checkpointId: "cp_a", generation: 1 };
    expect(view.showDiff(forged, diffA())).toBe(false);
    expect(view.lastRefusal).toBe("not-selected");
    expect(root.children).toHaveLength(0);
  });

  it("refuses a response for another id or another exact ref", () => {
    const root = rootElement();
    const view = new DiffView(asRoot(root));
    const selection = view.select("cp_a", REF_A);

    expect(
      view.showDiff(selection, diffA({ checkpoint_id: "cp_b" })),
    ).toBe(false);
    expect(view.lastRefusal).toBe("checkpoint-mismatch");
    expect(root.children).toHaveLength(0);

    expect(
      view.showDiff(
        selection,
        diffA({ checkpoint_ref: "refs/aconsole/checkpoints/other" }),
      ),
    ).toBe(false);
    expect(view.lastRefusal).toBe("ref-mismatch");
    expect(root.children).toHaveLength(0);
    expect(view.diff).toBeNull();
  });

  it("renders patch text as text, not as markup", () => {
    const root = rootElement();
    const view = new DiffView(asRoot(root));
    const selection = view.select("cp_b", REF_B);
    const hostile = [
      "--- a/index.html",
      "+++ b/index.html",
      "@@ -0,0 +1 @@",
      '+<script>globalThis.pwned = true</script>',
    ].join("\n");

    expect(view.showDiff(selection, diffB({ diff: hostile, paths: undefined }))).toBe(true);

    expect(byTag(root, "script")).toEqual([]);
    expect(byClass(root, "diff-text")[0]!.textContent).toContain(
      "<script>globalThis.pwned = true</script>",
    );
    expect(byClass(root, "diff-path").map((path) => path.textContent)).toEqual([
      "index.html",
    ]);
  });

  it("supports the shared showDiff entry point and ignores the older response", () => {
    const root = rootElement();
    const target = asRoot(root);
    const requestA = selectDiff("cp_a", REF_A, target);
    const requestB = selectDiff("cp_b", REF_B, target);

    expect(showDiff(requestB, diffB(), target)).toBe(true);
    expect(showDiff(requestA, diffA(), target)).toBe(false);
    expect(root.textContent).toContain("+checkpoint B only");
    expect(root.textContent).not.toContain("new checkpoint A");

    renderDiff(diffA({ checkpoint_id: "cp_c", checkpoint_ref: "refs/aconsole/checkpoints/cp_c" }), {
      checkpointId: "cp_c",
      generation: 3,
      ref: "refs/aconsole/checkpoints/cp_c",
    }, target);
    expect(root.textContent).toContain("new checkpoint A");
  });
});
