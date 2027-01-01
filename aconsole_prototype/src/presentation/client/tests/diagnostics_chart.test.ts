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
  chart.element.querySelectorAll<HTMLButtonElement>(".diag-chart-preview")[1]?.click();
  await settle();
  expect(chart.element.classList.contains("has-pick")).toBe(true);
  expect(calls.find(([method]) => method === "analysis.findings")?.[1])
    .toMatchObject({ extension: "pyright", check_id: "types", rule: "x", role: "test" });
  const boxes = chart.element.querySelectorAll<HTMLInputElement>(".diag-pick-item input");
  expect(boxes).toHaveLength(2);
  const primary = (): HTMLButtonElement | null => chart.element.querySelector(".diag-pick-actions .diag-primary");
  expect(primary()?.textContent).toBe("Исправить всю группу · 2…");
  primary()?.click();
  expect(groups).toEqual([[{ extension: "pyright", check_id: "types", rule: "x" }, 2, "x · pyright"]]);
  boxes[0]!.checked = false;
  boxes[0]!.dispatchEvent(new Event("change"));
  expect(primary()?.textContent).toBe("Исправить отмеченные · 1…");
  expect(chart.element.querySelector(".diag-pick-state")?.textContent).toBe("Показано 2 из 2 · Отмечено 1");
  primary()?.click();
  expect(fixed[0]?.targets.map((target) => target.path)).toEqual(["b.py"]);
});

test("the overview expands the ranked groups, then returns to the selected row", async () => {
  const items = Array.from({ length: 11 }, (_, index) => ({ ...GROUPS.items[0]!, key: String(index), rule: "R" + index }));
  const client = { request: async (method: string) => {
    if (method === "analysis.groups") return { ...GROUPS, groups: items.length, items };
    if (method === "analysis.findings") return FINDINGS;
    return { lines: [] };
  } } as unknown as WsClient;
  const chart = new ProblemsChart(document, client, "s", new DiagnosticsStore(), () => {}, () => {});
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  const visible = () => chart.element.querySelectorAll(".diag-chart-row:not([hidden])").length;
  const more = chart.element.querySelector<HTMLButtonElement>(".diag-chart-card > .diag-more")!;
  expect(visible()).toBe(8);
  more.click();
  expect(visible()).toBe(11);
  expect(more.getAttribute("aria-expanded")).toBe("true");
  const last = chart.element.querySelectorAll<HTMLButtonElement>(".diag-chart-preview")[10]!;
  last.click();
  await settle();
  expect(last.getAttribute("aria-pressed")).toBe("true");
  chart.element.querySelector<HTMLButtonElement>(".diag-pick-back")!.click();
  expect(document.activeElement).toBe(last);
  more.click();
  expect(visible()).toBe(8);
  expect(chart.element.classList.contains("has-pick")).toBe(false);
});

test("the selected finding keeps its line and code when a previous snippet arrives late", async () => {
  let finish: (snippet: unknown) => void = () => {};
  const first = new Promise((resolve) => { finish = resolve; });
  const client = { request: async (method: string, params: Record<string, unknown>) => {
    if (method === "analysis.groups") return GROUPS;
    if (method === "analysis.findings") return FINDINGS;
    return params.path === "a.py" ? first : { lines: ["second"] };
  } } as unknown as WsClient;
  const chart = new ProblemsChart(document, client, "s", new DiagnosticsStore(), () => {}, () => {});
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  chart.element.querySelectorAll<HTMLButtonElement>(".diag-chart-preview")[1]!.click();
  await settle();
  const rows = chart.element.querySelectorAll<HTMLButtonElement>(".diag-pick-open");
  rows[1]!.click();
  await settle();
  finish({ lines: ["first"] });
  await settle();
  expect(rows[1]?.getAttribute("aria-current")).toBe("true");
  expect(chart.element.querySelector(".diag-snippet h4")?.textContent).toBe("b.py:9");
  expect(chart.element.querySelector(".diag-code-lines")?.textContent).toBe("second");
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

function bigGroup(count: number): { calls: Record<string, unknown>[]; client: WsClient } {
  const calls: Record<string, unknown>[] = [];
  const all = Array.from({ length: count }, (_, index) => ({ extension_id: "ruff", check_id: "lint", rule: "I001",
    severity: "warning", path: `f${index}.py`, line: 1, column: 1, message: "m" }));
  const client = { request: async (method: string, params: Record<string, unknown>) => {
    if (method === "analysis.groups") {
      return { ...GROUPS, total: count, totals: { errors: 0, warnings: count, notes: 0 }, groups: 1,
        items: [{ ...GROUPS.items[0], count, warnings: count, files: count }] };
    }
    if (method === "analysis.findings") {
      calls.push(params);
      const start = params.cursor ? Number(params.cursor) : 0;
      const end = Math.min(count, start + Number(params.limit));
      return { freshness: GROUPS.freshness, total: count, items: all.slice(start, end),
        next_cursor: end < count ? String(end) : null };
    }
    return { path: "f0.py", state: "ok", lines: [] };
  } } as unknown as WsClient;
  return { calls, client };
}

test.each([1, 50, 51, 80])("a group of %i: the button, the ticks and the sent findings agree", async (count) => {
  const { calls, client } = bigGroup(count);
  const fixed: (readonly FixTarget[])[] = [];
  const whole: number[] = [];
  const chart = new ProblemsChart(document, client, "s", new DiagnosticsStore(),
    (_extra, total) => { whole.push(total); }, (targets) => { fixed.push(targets); });
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  chart.element.querySelector<HTMLButtonElement>(".diag-chart-preview")?.click();
  await settle();
  const primary = (): HTMLButtonElement => chart.element.querySelector<HTMLButtonElement>(".diag-pick-actions .diag-primary")!;
  expect(primary().textContent).toBe(`Исправить всю группу · ${count}…`);
  const shown = Math.min(50, count);
  expect(chart.element.querySelector(".diag-pick-state")?.textContent).toBe(`Показано ${shown} из ${count} · Исправляется вся группа`);
  const more = Array.from(chart.element.querySelectorAll("button")).find((node) => node.textContent?.startsWith("Показать ещё"));
  expect(more?.textContent ?? "").toBe(count > 50 ? `Показать ещё ${Math.min(50, count - 50)}` : "");
  const box = chart.element.querySelector<HTMLInputElement>(".diag-pick-item input")!;
  box.checked = false;
  box.dispatchEvent(new Event("change"));
  expect(primary().textContent).toBe(`Исправить отмеченные · ${shown - 1}…`);
  expect(primary().disabled).toBe(shown - 1 === 0);
  // The whole-group action is gone until the choice is reset.
  expect(Array.from(chart.element.querySelectorAll("button")).some((node) => node.textContent?.startsWith("Исправить всю группу"))).toBe(false);
  if (count > 50) {
    more?.click();
    await settle();
    expect(calls.at(-1)?.cursor).toBe("50");
    expect(chart.element.querySelectorAll(".diag-pick-item")).toHaveLength(count);
    // Rows of the next page come unticked into a manual choice.
    expect(primary().textContent).toBe("Исправить отмеченные · 49…");
  }
  if (shown - 1 > 0) {
    primary().click();
    expect(fixed[0]).toHaveLength(shown - 1);
    expect(fixed[0]?.some((target) => target.path === "f0.py")).toBe(false);
  }
  Array.from(chart.element.querySelectorAll<HTMLButtonElement>("button")).find((node) => node.textContent === "Сбросить выбор")?.click();
  expect(primary().textContent).toBe(`Исправить всю группу · ${count}…`);
  primary().click();
  expect(whole).toEqual([count]);
});

test("an empty filtered chart explains the result and offers a reset", async () => {
  const client = { request: async () => ({ ...GROUPS, total: 0, groups: 0, items: [],
    totals: { errors: 0, warnings: 0, notes: 0 } }) } as unknown as WsClient;
  const store = new DiagnosticsStore();
  store.setFilters({ rule: "missing" });
  const chart = new ProblemsChart(document, client, "s", store, () => {}, () => {});
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  expect(chart.element.textContent).toContain("Проблем по этому фильтру нет");
  const reset = Array.from(chart.element.querySelectorAll<HTMLButtonElement>("button"))
    .find((button) => button.textContent === "Сбросить фильтр");
  reset?.click();
  expect(store.filters.rule).toBe("");
});


test("a chart bar opens its filtered list without dropping other filters", async () => {
  const client = { request: async () => GROUPS } as unknown as WsClient;
  const store = new DiagnosticsStore();
  store.setFilters({ role: "test" });
  store.setMode("chart");
  const chart = new ProblemsChart(document, client, "s", store, () => {}, () => {});
  document.body.replaceChildren(chart.element);
  await chart.reload();
  await settle();
  chart.element.querySelectorAll<HTMLButtonElement>(".diag-chart-pick")[1]?.click();
  expect(store.mode).toBe("list");
  expect(store.filters).toMatchObject({ role: "test", extension: "pyright", check_id: "types", rule: "x" });
});

test("Escape from the finding inspector returns focus to its opening row", async () => {
  const { ProblemsView } = await import("../src/views/diagnostics/problems_view");
  const client = { request: async () => ({ state: "ok", lines: [] }) } as unknown as WsClient;
  const store = new DiagnosticsStore();
  const view = new ProblemsView(document, client, "s", store, () => {}, () => {}, () => {}, () => {}, () => {});
  document.body.replaceChildren(view.element);
  const row = document.createElement("button");
  row.className = "diag-item-open";
  view.element.querySelector(".diag-list")?.append(row);
  expect(row.isConnected).toBe(true);
  store.subscribe(() => view.showSelected());
  row.focus();
  store.select(FINDINGS.items[0]!);
  const inspector = view.element.querySelector<HTMLElement>(".diag-inspector")!;
  expect(inspector.hidden).toBe(false);
  inspector.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  expect(store.selected).toBeNull();
  expect(document.activeElement).toBe(row);
});
