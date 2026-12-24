// @vitest-environment happy-dom
import { expect, test } from "vitest";
import type { FixTarget } from "../src/contracts/finding_fix";
import type { FixBatchView } from "../src/contracts/fix_batch";
import { DiagnosticsStore } from "../src/store/diagnostics_store";
import type { WsClient } from "../src/transport/ws_client";
import { FixProgress } from "../src/views/diagnostics/fix_progress";
import { ProblemsChart } from "../src/views/diagnostics/problems_chart";

const GROUPS = {
  freshness: { revision: 1, state_seq: 1, health: "findings", incomplete: [] }, group_by: "rule", total: 26,
  files: 3, groups: 2, totals: { errors: 2, warnings: 24, notes: 0 },
  items: [
    { kind: "rule", key: "ruff/lint/I001", extension_id: "ruff", check_id: "lint", rule: "I001", count: 24, errors: 0, warnings: 24, notes: 0, files: 2 },
    { kind: "rule", key: "pyright/types/x", extension_id: "pyright", check_id: "types", rule: "x", count: 2, errors: 2, warnings: 0, notes: 0, files: 1 }],
};
const FINDINGS = {
  freshness: GROUPS.freshness, total: 2, items: [
    { extension_id: "pyright", check_id: "types", rule: "x", severity: "error", path: "a.py", line: 3, column: 1, message: "bad" },
    { extension_id: "pyright", check_id: "types", rule: "x", severity: "error", path: "b.py", line: 9, column: 2, message: "worse" }],
};

const settle = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 30));

test("the chart chooses a group, shows its findings and fixes only the kept ones", async () => {
  const calls: [string, Record<string, unknown>][] = [];
  const client = { request: async (method: string, params: Record<string, unknown>) => {
    calls.push([method, params]);
    if (method === "analysis.groups") return GROUPS;
    if (method === "analysis.findings") return FINDINGS;
    return { path: "a.py", state: "ok", first_line: 1, lines: ["x = 1"], target: 1 };
  } } as unknown as WsClient;
  const store = new DiagnosticsStore();
  store.setFilters({ role: "test" });
  const fixed: { targets: readonly FixTarget[]; title: string }[] = [];
  const groups: unknown[] = [];
  const chart = new ProblemsChart(document, client, "s", store, (extra, count, title) => { groups.push([extra, count, title]); },
    (targets, title) => { fixed.push({ targets, title }); });
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  expect(calls[0]?.[1]).toMatchObject({ role: "test", group_by: "rule", limit: 100 });
  const bars = chart.element.querySelectorAll<HTMLButtonElement>(".diag-chart-pick");
  expect(bars).toHaveLength(2);
  expect(bars[1]?.dataset.level).toBe("error");
  expect(chart.element.querySelector(".diag-donut text")?.textContent).toBe("26");
  bars[1]?.click();
  await settle();
  expect(chart.element.classList.contains("has-pick")).toBe(true);
  expect(calls.find(([method]) => method === "analysis.findings")?.[1])
    .toMatchObject({ extension: "pyright", check_id: "types", rule: "x", role: "test" });
  const boxes = chart.element.querySelectorAll<HTMLInputElement>(".diag-pick-item input");
  expect(boxes).toHaveLength(2);
  const fix = chart.element.querySelector<HTMLButtonElement>(".diag-pick-actions .diag-primary");
  fix?.click();
  expect(groups).toHaveLength(1);
  boxes[0]!.checked = false;
  boxes[0]!.dispatchEvent(new Event("change"));
  expect(fix?.textContent).toBe("Исправить выбранные 1…");
  fix?.click();
  expect(fixed[0]?.targets.map((target) => target.path)).toEqual(["b.py"]);
});

test("the batch bar counts every state and opens one", () => {
  const chosen: string[] = [];
  const progress = new FixProgress(document, (segment) => { chosen.push(segment); });
  const view = { batch: { batch_id: "b", title: "t", created_at_ms: 1, method: "smart", total: 24 }, state: "running",
    counts: { applied: 14, review: 3, running: 2, queued: 4, failed: 1 }, processed: 18, confirmed: 14 } as FixBatchView;
  const running = [{ fix_id: "f", state: "running", method: "model", stage: "verify", profile_id: "agent",
    target: { extension_id: "ruff", check_id: "lint", rule: "C901", path: "src/r.py", line: 84, message: "m" } }];
  progress.show(view, 24, "", running);
  const parts = Array.from(progress.element.querySelectorAll<HTMLButtonElement>(".fix-bar-part"));
  expect(parts.map((part) => [part.dataset.segment, part.querySelector("strong")?.textContent])).toEqual([
    ["confirmed", "14"], ["review", "3"], ["running", "2"], ["queued", "4"], ["attention", "1"]]);
  expect(progress.element.querySelector(".fix-totals")?.textContent)
    .toBe("Завершено 15 из 24 · Осталось 9 · Из них ждут решения 3");
  expect(progress.element.querySelector(".fix-worker")?.textContent).toContain("src/r.py:84");
  parts[1]?.click();
  expect(chosen).toEqual(["review"]);
});
