// @vitest-environment happy-dom
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import type { WebState, WebTaskView } from "../src/contracts/web";
import type { CompanionLink } from "../src/store/companion_link";
import { currentDialog, WEB_PROFILE, WEB_TITLE, WebSessions } from "../src/store/web_sessions";
import type { WsClient } from "../src/transport/ws_client";
import { SessionMenu, type SessionActions } from "../src/views/session_menu";
import { ShellView } from "../src/views/shell_view";
import { WebPanel } from "../src/views/web_panel";

const task = (id: string, more: Partial<WebTaskView> = {}): WebTaskView => ({
  task_id: id, provider_id: "gemini", mode_id: "chat", skill_id: "", skill_version: "", title: id, prompt: "",
  state: "imported", session_url: "", updated_at_ms: 1, session_id: "web", ...more,
});
const site = (id: string, title: string) => ({ id, title, url: "https://x/", terms: "", auto: true,
  modes: [{ id: "chat", title: "Чат", hint: "", documented: true, available: null, checked_at_ms: null }] });
const state = (tasks: WebTaskView[]): WebState => ({
  providers: [site("gemini", "Gemini"), site("kimi", "Kimi")], skills: [], tasks, obstacle: "" });

function rig(tasks: WebTaskView[]) {
  const calls: [string, Record<string, unknown>][] = [];
  const client = { request: (method: string, params: Record<string, unknown>) => {
    calls.push([method, params]);
    return Promise.resolve({ ...state(tasks), selected: params["task_id"] ?? null });
  } } as unknown as WsClient;
  const companion = { states: new Map(), errors: new Map(), received: 0, version: null, outdated: false,
    subscribe: () => () => {}, hello: () => {}, canReveal: () => false } as unknown as CompanionLink;
  return { calls, client, companion };
}
const settle = () => new Promise((done) => { setTimeout(done, 5); });

it("names the built-in agent as the daemon does", () => {
  const source = readFileSync(resolve(import.meta.dirname, "../../../contracts/web_session.py"), "utf8");
  expect(source).toContain(`"${WEB_PROFILE}"`);
  expect(source).toContain(`"${WEB_TITLE}"`);
});

it("goes on in the dialog that was asked last, also after a return to an earlier site", () => {
  const [old, next] = [task("old", { updated_at_ms: 9, asked_at_ms: 1 }), task("new", { continues: "old", asked_at_ms: 2 })];
  expect(currentDialog([old, next])?.task_id).toBe("new");
  expect(currentDialog([next, { ...old, asked_at_ms: 3 }])?.task_id).toBe("old");
  expect(currentDialog([])).toBeUndefined();
});

it("tells the row of a session what its dialog waits for", async () => {
  const { client, companion } = rig([task("a", { head_state: "sent" }),
    task("b", { session_id: "other", head_state: "needs_user", provider_id: "kimi" })]);
  const web = new WebSessions(client, companion, () => {});
  await web.refresh();
  expect(web.of("web")).toEqual({ site: "Gemini", text: "ждёт ответа", busy: true, action: false });
  expect(web.of("other")).toMatchObject({ site: "Kimi", action: true });
  expect(web.of("empty")).toBeUndefined();
  web.dispose();
});

it("opens a Web session on its dialog and has no terminal there", () => {
  const terminals: string[] = [];
  const root = document.createElement("div");
  const shell = new ShellView(root, { isWeb: ({ sessionId }) => sessionId === "web",
    createTerminal: (_host, { sessionId }) => { terminals.push(sessionId); return { write: () => {} }; } });
  const tab = (id: string) => root.querySelector<HTMLButtonElement>(`.shell-tab[data-panel="${id}"]`)!;
  shell.showWorkspace({ projectId: "p", sessionId: "web" });
  expect([shell.activePanel, tab("terminal").hidden, tab("web").textContent]).toEqual(["web", true, "Диалог"]);
  shell.selectPanel("web");
  expect(shell.activePanel).toBe("web");
  shell.selectPanel("plan");
  shell.selectPanel("plan");
  expect(shell.activePanel).toBe("web");
  expect(terminals).toEqual([]);
  shell.showWorkspace({ projectId: "p", sessionId: "cli" });
  expect([shell.activePanel, tab("terminal").hidden, tab("web").textContent]).toEqual(["terminal", false, "Web"]);
  expect(terminals).toEqual(["cli"]);
});

it("offers no CLI in the menu of a Web session", () => {
  const menu = new SessionMenu(document, {} as SessionActions, ["claude"], () => {});
  const item = document.createElement("li");
  const target = { sessionId: "s", title: "S", archived: false, running: false, item, anchor: item };
  menu.open(target);
  expect(menu.element.textContent).toContain("Запустить claude");
  menu.close();
  menu.open({ ...target, web: true });
  expect(menu.element.textContent).not.toContain("Запустить");
});

it("shows only the dialogs of its session and starts new ones in it", async () => {
  sessionStorage.clear();
  const { calls, client, companion } = rig([task("mine", { session_id: "cli" }), task("foreign"),
    task("idea", { session_id: "", origin_session: "concept:x" })]);
  const host = document.createElement("div");
  new WebPanel(host, client, { projectId: "p", sessionId: "cli" }, companion);
  await settle();
  expect([...host.querySelectorAll(".web-list strong")].map((node) => node.textContent)).toEqual(["mine", "idea"]);

  const empty = document.createElement("div");
  new WebPanel(empty, client, { projectId: "p", sessionId: "fresh" }, companion, true);
  await settle();
  expect(empty.querySelector<HTMLElement>(".web-new")?.hidden).toBe(true);
  expect(empty.querySelector<HTMLElement>(".web-list")?.hidden).toBe(true);
  empty.querySelector<HTMLTextAreaElement>(".web-composer textarea")!.value = "Вопрос";
  empty.querySelector("form")!.dispatchEvent(new Event("submit", { cancelable: true }));
  await settle();
  expect(calls.find(([method]) => method === "web.ask")?.[1]).toMatchObject({ session_id: "fresh", text: "Вопрос" });
});
