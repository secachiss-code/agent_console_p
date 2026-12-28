import { describe, expect, it } from "vitest";
import { explain, readProjects, remaining } from "../src/store/project_list";
import { WorkbenchLayout } from "../src/store/workbench_layout";

function memory(): Pick<Storage, "getItem" | "setItem"> {
  const values = new Map<string, string>();
  return { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => { values.set(key, value); } };
}

describe("WorkbenchLayout", () => {
  it("starts with the daemon's project and returns to the last one used", () => {
    const layout = new WorkbenchLayout(memory());
    layout.reconcile(["a", "b", "c"], "b");
    expect(layout.active).toBe("b");
    layout.activate("c");
    layout.activate("a");
    layout.reconcile(["b", "c"]);
    expect(layout.active).toBe("c");
    layout.reconcile([]);
    expect(layout.active).toBeNull();
    expect(layout.shown(false)).toEqual([]);
  });

  it("keeps the pair on a narrow screen and after a reload, but not a closed project", () => {
    const store = memory();
    const layout = new WorkbenchLayout(store);
    layout.reconcile(["a", "b", "c"], "a");
    layout.activate("a");
    layout.activate("b");
    layout.toggleSide();
    expect(layout.shown(false)).toEqual(["b", "a"]);
    expect(layout.shown(true)).toEqual(["b"]);
    layout.activate("c");
    expect(layout.shown(false)).toEqual(["c", "a"]);
    layout.move("c", "a");
    layout.remember("c", { session: "s1", panel: "index" });

    const again = new WorkbenchLayout(store);
    again.reconcile(["a", "b", "c"], "b");
    expect(again.order).toEqual(["c", "a", "b"]);
    expect(again.shown(false)).toEqual(["c", "a"]);
    expect(again.place("c")).toEqual({ session: "s1", panel: "index" });
    again.reconcile(["a", "b"]);
    expect(again.shown(false)).toEqual(["a"]);
  });

  it("chooses a neighbour without replacing the focused pane", () => {
    const store = memory();
    const layout = new WorkbenchLayout(store);
    layout.reconcile(["a", "b", "c"], "b");
    layout.showBeside("c");
    expect(layout.shown(false)).toEqual(["b", "c"]);
    layout.activate("c");
    layout.showBeside("a");
    expect(layout.shown(true)).toEqual(["c"]);
    expect(new WorkbenchLayout(store).shown(false)).toEqual(["a", "c"]);
    layout.showBeside("c");
    layout.showBeside("closed");
    expect(layout.shown(false)).toEqual(["a", "c"]);
  });

  it("survives a damaged layout", () => {
    const layout = new WorkbenchLayout({ getItem: () => "{oops", setItem: () => {} });
    layout.reconcile(["a"]);
    expect(layout.active).toBe("a");
  });
});

it("explains a full daemon by the next project that closes", () => {
  const [row] = readProjects([{ project_id: "a", name: "A", root: "/x/A", state: "warning",
    epoch: "e", closes_at_ms: Date.now() + 40_000 }]);
  const error = { message: "busy", data: { details: { reason: "limit", limit: 2 } } };
  expect(explain(error, row ? [row] : [])).toMatch(/Открыто проектов: 2.*«A», через 0:(40|39)/);
  expect(explain(error, [])).toContain("Закройте один из открытых");
  expect(remaining(61_000, 0)).toBe("1:01");
});
