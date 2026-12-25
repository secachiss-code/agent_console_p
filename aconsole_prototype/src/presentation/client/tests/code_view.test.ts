// @vitest-environment happy-dom
import { expect, test } from "vitest";
import type { WsClient } from "../src/transport/ws_client";
import { explain } from "../src/views/code/code_file_card";
import { CodeView } from "../src/views/code/code_view";
import { patchStats, renderPatch } from "../src/views/code/patch_view";

const MAP = {
  role: "source", total: { files: 2, lines: 600 }, shown: 2,
  files: [{ path: "src/index/reader.py", language: "python", role: "source", lines: 482, metrics: "ok" },
    { path: "client/view.ts", language: "typescript", role: "source", lines: 118, metrics: "ok" }],
  languages: [{ language: "python", files: 1, lines: 482 }, { language: "typescript", files: 1, lines: 118 }],
  roles: [{ role: "source", files: 2, lines: 600 }, { role: "test", files: 1, lines: 20 }],
  coverage: [{ metrics: "ok", files: 2 }],
  complex: [{ path: "src/index/reader.py", qualname: "Reader.parse", name: "parse", line_start: 84, line_end: 120, complexity: 17 }],
};
const FILE = {
  path: "src/index/reader.py", language: "python", language_source: "extension", language_detail: ".py",
  role: "source", role_source: "default", role_detail: "", lines: 3, inline_tests: 0, metrics: "ok",
  text: "def parse(a):\n    if a:\n        return 1\n", state: null, overrides: [],
  functions: [{ qualname: "parse", name: "parse", line_start: 1, line_end: 3, complexity: 2, test: 0, points: [["condition", 2]] }],
};

function fakeClient(calls: Record<string, unknown>[], map = MAP): WsClient {
  return {
    request: async (_method: string, params: Record<string, unknown>) => {
      calls.push(params);
      const view = params.view;
      if (view === "map") return { data: map };
      if (view === "file") return { data: FILE };
      if (view === "changes") return { data: { mode: "worktree", repository: true, files: [
        { path: "src/index/reader.py", status: "M", added: 12, removed: 5, role: "source", detected_at_ms: 2 },
        { path: "tests/test_reader.py", status: "A", added: 28, removed: 0, role: "test", detected_at_ms: 1 }] } };
      if (view === "patch") return { data: { path: params.path, diff: "@@ -81,2 +81,2 @@\n def parse():\n-    old\n+    new\n" } };
      if (view === "git") return { data: { repository: true, branch: "main", head: "a31f", refs: [
        { name: "main", ref: "refs/heads/main", oid: "a31f", current: true, remote: false, upstream: "", track: "", at_ms: 1 }],
        history: [{ graph: "* ", oid: "a31f0000", parents: ["b72d"], author: "A", at_ms: 1, refs: ["HEAD -> main"], subject: "Упростить разбор" }] } };
      return { data: null };
    },
  } as unknown as WsClient;
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("overview shows the map, the most complex functions and opens a file with its complexity", async () => {
  const calls: Record<string, unknown>[] = [];
  const view = new CodeView(document, fakeClient(calls), "s1");
  document.body.replaceChildren(view.switcher, view.element);
  await settle();
  expect(calls[0]).toMatchObject({ panel: "index", view: "map", role: "source" });
  const tiles = view.element.querySelectorAll<HTMLButtonElement>(".code-tile");
  expect(tiles).toHaveLength(2);
  expect(view.element.querySelector(".code-complex-item")?.textContent).toContain("Reader.parse");
  expect(view.element.querySelector(".code-legend")?.textContent).toContain("80%");
  tiles[0]!.click();
  await settle();
  expect(tiles[0]!.getAttribute("aria-current")).toBe("true");
  const bar = view.element.querySelector<HTMLButtonElement>(".code-bar-button");
  if (bar === null) throw new Error(view.element.querySelector(".code-file")?.textContent ?? "no card");
  bar.click();
  expect(view.element.querySelector(".code-breakdown")?.textContent).toContain("2 = 1 базовый путь + 1 условие");
  expect(view.element.querySelectorAll(".code-line")).toHaveLength(4);
});

test("overview expands the ranking and switches statistics without losing the selected report", async () => {
  const complex = Array.from({ length: 12 }, (_, index) => ({
    ...MAP.complex[0]!, qualname: `Reader.parse${index}`, line_start: 84 + index,
  }));
  const view = new CodeView(document, fakeClient([], { ...MAP, complex }), "s1");
  document.body.replaceChildren(view.switcher, view.element);
  await settle();
  const visible = () => view.element.querySelectorAll(".code-complex-list li:not([hidden])").length;
  const more = view.element.querySelector<HTMLButtonElement>(".code-more")!;
  expect(visible()).toBe(5);
  more.click();
  expect(visible()).toBe(12);
  expect(more.getAttribute("aria-expanded")).toBe("true");
  const report = view.element.querySelector<HTMLSelectElement>(".code-tables select")!;
  expect(report.options).toHaveLength(5);
  report.value = "Самые большие файлы";
  report.dispatchEvent(new Event("change"));
  expect(view.element.querySelectorAll(".code-table")).toHaveLength(1);
  expect(view.element.querySelector(".code-table")?.textContent).toContain("reader.py");
  view.refresh();
  await settle();
  expect(report.value).toBe("Самые большие файлы");
  expect(visible()).toBe(12);
  view.element.querySelector<HTMLButtonElement>(".code-more")!.click();
  expect(visible()).toBe(5);
});

test("DIFF groups files by role, shows the patch and Git opens a commit in DIFF", async () => {
  const calls: Record<string, unknown>[] = [];
  const view = new CodeView(document, fakeClient(calls), "s1");
  document.body.replaceChildren(view.switcher, view.element);
  view.switcher.querySelector<HTMLButtonElement>('[data-value="diff"]')!.click();
  await settle(); await settle();
  const groups = [...view.element.querySelectorAll(".code-change-group h4")].map((node) => node.textContent);
  expect(groups).toEqual(["Исходники · 1", "Тесты · 1"]);
  expect(view.element.querySelector(".code-patch-box")?.textContent).toContain("+1 −1");
  view.switcher.querySelector<HTMLButtonElement>('[data-value="git"]')!.click();
  await settle(); await settle();
  expect(view.element.querySelector(".code-git-status")?.textContent).toContain("⎇ main");
  view.element.querySelector<HTMLButtonElement>(".code-git-commit")!.click();
  await settle(); await settle();
  [...view.element.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent === "Открыть в DIFF")!.click();
  await settle();
  expect(calls.at(-2)).toMatchObject({ view: "changes", mode: "commit", target: "a31f0000", parent: 1 });
  expect(view.switcher.dataset.current).toBe("DIFF");
  expect(view.element.querySelector<HTMLButtonElement>(".code-back")?.hidden).toBe(false);
});

test("explanations and patches", () => {
  expect(explain({ qualname: "p", name: "p", line_start: 1, line_end: 9, complexity: 17, test: 0,
    points: [...Array(10).fill(["condition", 2]), ...Array(4).fill(["loop", 3]), ["boolean", 4], ["boolean", 5]] }))
    .toBe("17 = 1 базовый путь + 10 условий + 4 цикла + 2 логических перехода");
  const pre = renderPatch(document, "diff --git a/x b/x\n@@ -1,2 +1,2 @@\n a\n-b\n+<b>c</b>\n");
  const rows = [...pre.querySelectorAll<HTMLElement>(".code-patch-line")];
  expect(rows.map((row) => row.dataset.kind ?? "")).toEqual(["hunk", "", "del", "add", ""]);
  expect(pre.innerHTML).not.toContain("<b>");
  expect(patchStats("--- a\n+++ b\n+x\n-y\n-z\n")).toEqual({ added: 1, removed: 2 });
});
