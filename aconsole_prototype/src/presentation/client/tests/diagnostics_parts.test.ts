// @vitest-environment happy-dom
import { expect, test } from "vitest";
import { DiagnosticsStore } from "../src/store/diagnostics_store";
import { findings, plural, ruleTitle } from "../src/views/diagnostics/labels";
import { squarify } from "../src/views/diagnostics/treemap_layout";

test("squarify fills the box with areas of the values", () => {
  const box = { x: 0, y: 0, w: 600, h: 400 };
  const values = [60, 30, 20, 10, 5];
  const rects = squarify(values, box);
  expect(rects).toHaveLength(values.length);
  const total = values.reduce((a, b) => a + b, 0);
  rects.forEach((rect, index) => {
    expect(rect.w * rect.h).toBeCloseTo((values[index]! / total) * box.w * box.h, 3);
    expect(rect.x).toBeGreaterThanOrEqual(-1e-6);
    expect(rect.y).toBeGreaterThanOrEqual(-1e-6);
    expect(rect.x + rect.w).toBeLessThanOrEqual(box.w + 1e-6);
    expect(rect.y + rect.h).toBeLessThanOrEqual(box.h + 1e-6);
  });
  expect(squarify(values, box)).toEqual(rects);
});

test("squarify keeps tiles close to squares", () => {
  const rects = squarify([1, 1, 1, 1], { x: 0, y: 0, w: 200, h: 200 });
  for (const rect of rects) expect(Math.max(rect.w / rect.h, rect.h / rect.w)).toBeLessThan(1.01);
  expect(squarify([], { x: 0, y: 0, w: 10, h: 10 })).toEqual([]);
  expect(squarify([0, 0], { x: 0, y: 0, w: 10, h: 10 }).every((rect) => rect.w === 0)).toBe(true);
});

test("a chart filter goes back to the list and keeps the other filters", () => {
  const store = new DiagnosticsStore();
  const seen: string[] = [];
  store.subscribe((what) => { seen.push(what); });
  store.setFilters({ search: "subprocess" });
  store.setMode("visual");
  store.setFilters({ rule: "S603" }, true);
  expect(store.mode).toBe("list");
  expect(store.filters.search).toBe("subprocess");
  expect(store.choice()).toMatchObject({ rule: "S603", search: "subprocess" });
  expect(store.active().map(([key]) => key)).toEqual(["rule", "search"]);
  expect(seen).toEqual(["filters", "mode", "filters"]);
});

test("a changed filter forgets the chosen finding; a batch opens Fixes", () => {
  const store = new DiagnosticsStore();
  store.select({ extension_id: "ruff", check_id: "lint", rule: "S603", severity: "warning",
    path: "a.py", line: 1, column: 1, message: "m" } as never);
  store.setFilters({ severity: "error" });
  expect(store.selected).toBeNull();
  store.openBatch("b1");
  expect(store.section).toBe("fixes");
  expect(store.batch).toBe("b1");
});

test("Russian numbers and rule titles", () => {
  expect(findings(1)).toBe("1 замечание");
  expect(findings(3)).toBe("3 замечания");
  expect(findings(11)).toBe("11 замечаний");
  expect(plural(22, "файл", "файла", "файлов")).toBe("22 файла");
  expect(ruleTitle("S603")).toContain("subprocess");
  expect(ruleTitle("XYZ1", "Some message")).toBe("Some message");
  expect(ruleTitle("XYZ1")).toBe("XYZ1");
});

test("diagnostics starts in the list and restores an explicitly chosen chart", () => {
  localStorage.removeItem("aconsole.diagnostics.mode");
  expect(new DiagnosticsStore().mode).toBe("list");
  localStorage.setItem("aconsole.diagnostics.mode", "chart");
  expect(new DiagnosticsStore().mode).toBe("chart");
  localStorage.removeItem("aconsole.diagnostics.mode");
});
