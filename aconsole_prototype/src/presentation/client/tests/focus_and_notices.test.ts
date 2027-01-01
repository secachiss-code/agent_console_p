// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ApprovalQueue } from "../src/store/approval_queue";
import { DiagnosticsStore } from "../src/store/diagnostics_store";
import type { WsClient } from "../src/transport/ws_client";
import { ApprovalPanel } from "../src/views/approval_panel";
import { ProblemsView } from "../src/views/diagnostics/problems_view";
import { ProjectSwitcher } from "../src/views/project_switcher";

const ITEM = { extension_id: "ruff", check_id: "lint", rule: "S603", severity: "warning",
  path: "a.py", line: 1, column: 1, message: "m" } as never;

beforeEach(() => { document.body.replaceChildren(); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); });

function diagnostics() {
  const client = { request: async (method: string) => method === "analysis.groups"
    ? { items: [], groups: 0, total: 0, totals: {} } : { state: "ok", lines: [] } } as unknown as WsClient;
  const store = new DiagnosticsStore();
  store.mode = "list";
  const view = new ProblemsView(document, client, "s", store, () => {}, () => {}, () => {}, () => {}, () => {});
  store.subscribe(() => { view.showSelected(); });
  const row = document.createElement("button");
  row.className = "diag-item-open";
  view.element.querySelector(".diag-list")!.append(row);
  const terminal = document.createElement("textarea");
  document.body.append(view.element, terminal);
  const inspector = view.element.querySelector<HTMLElement>(".diag-inspector")!;
  return { store, view, row, terminal, inspector };
}

test("a finding that a new check removed closes without taking the focus from the terminal", async () => {
  const { store, view, terminal, inspector } = diagnostics();
  store.select(ITEM);
  terminal.focus();
  await view.reload();
  await vi.waitFor(() => { expect(store.selected).toBeNull(); });
  expect(inspector.hidden).toBe(true);
  expect(document.activeElement).toBe(terminal);
});

test("a search with an open finding keeps the focus in the search", () => {
  const { store, view, inspector } = diagnostics();
  store.select(ITEM);
  const search = view.element.querySelector<HTMLInputElement>(".diag-search")!;
  search.focus();
  store.setFilters({ search: "x" });
  expect(inspector.hidden).toBe(true);
  expect(document.activeElement).toBe(search);
});

test("closing the finding from inside the inspector goes back to the list", () => {
  const { store, row, inspector } = diagnostics();
  store.select(ITEM);
  expect(inspector.contains(document.activeElement)).toBe(true);
  store.select(null);
  expect(document.activeElement).toBe(row);
});

test("the approval countdown is not announced, the request is", () => {
  vi.useFakeTimers();
  const request = { id: "1", session_id: "s", agent: "claude", tool: "Bash", summary: "ls", reason: "",
    suggestion: "", level: "low", native: false, expires_ms: Date.now() + 60_000 };
  const queue = { requests: [request], subscribe: () => () => {} } as unknown as ApprovalQueue;
  const panel = new ApprovalPanel(document.body, queue, () => "Сессия", () => {});
  const clock = document.querySelector(".approval-panel-timer")!;
  const before = clock.textContent;
  vi.advanceTimersByTime(3000);
  expect(clock.textContent).not.toBe(before);
  expect(clock.closest("[aria-live]")?.getAttribute("aria-live")).toBe("off");
  expect(document.querySelector(".approval-panel-summary")!.closest("[aria-live]")?.getAttribute("aria-live"))
    .toBe("polite");
  panel.dispose();
});

test("a copied project path is a status; only a failed copy is an error", async () => {
  const write = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();
  const project = { project_id: "p", name: "demo", root: "/srv/demo", exists: true, state: "closed" };
  const anchor = document.createElement("button");
  const menu = new ProjectSwitcher(document, anchor, { list: async () => [project] } as never);
  document.body.append(anchor, menu.element);
  await menu.show();
  const error = menu.element.querySelector(".project-menu-error")!;
  const notice = menu.element.querySelector(".project-menu-notice")!;
  const copy = menu.element.querySelector<HTMLButtonElement>(".project-copy")!;
  copy.click();
  await vi.waitFor(() => { expect(notice.textContent).toBe("Путь скопирован"); });
  expect(write).toHaveBeenCalledWith("/srv/demo");
  expect(error.textContent).toBe("");
  write.mockRejectedValue(new Error("denied"));
  copy.click();
  await vi.waitFor(() => { expect(error.textContent).toContain("/srv/demo"); });
  expect(notice.textContent).toBe("");
  menu.dispose();
});
