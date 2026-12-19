// @vitest-environment happy-dom
import { beforeEach, describe, expect, it } from "vitest";

import type { WsClient } from "../src/transport/ws_client";
import {
  AgentUsageSidebar, parseSidebarPrefs, resetSidebarPrefsForTests, setSidebarPrefs, SIDEBAR_PREFS_KEY, USAGE_SECTIONS,
} from "../src/views/agent_usage_sidebar";

const offline = { state: "closed", request: async () => ({}) } as unknown as WsClient;

function sidebar(): { view: AgentUsageSidebar; host: HTMLElement; aside: HTMLElement } {
  const host = document.createElement("div");
  document.body.append(host);
  const view = new AgentUsageSidebar(host, offline, "session-1");
  return { view, host, aside: host.querySelector("aside")! };
}

const order = (aside: HTMLElement): string[] =>
  Array.from(aside.querySelectorAll<HTMLElement>(".agent-usage-body > details")).map((box) => box.dataset.section ?? "");

describe("AgentUsageSidebar", () => {
  beforeEach(() => {
    localStorage.clear();
    resetSidebarPrefsForTests();
  });

  it("parses stored settings and repairs unknown or missing sections", () => {
    const prefs = parseSidebarPrefs({ width: 9999, order: ["tools", "bogus", "tools"], hidden: ["limits", "x"], collapsed: true });
    expect(prefs.width).toBe(560);
    expect(prefs.order[0]).toBe("tools");
    expect([...prefs.order].sort()).toEqual([...USAGE_SECTIONS].sort());
    expect(prefs.hidden).toEqual(["limits"]);
    expect(prefs.collapsed).toBe(true);
  });

  it("keeps an open control when only the agent state changes", () => {
    const { view, aside } = sidebar();
    view.setAgent("claude", true, false);
    const scope = aside.querySelector("select[aria-label='Область активности']");
    view.setAgent("claude", true, true);
    expect(aside.querySelector("select[aria-label='Область активности']")).toBe(scope);
    expect(aside.querySelector(".agent-usage-state")?.textContent).toContain("Выполняется");
    view.dispose();
  });

  it("hides, reorders and folds sections, and remembers the choice", () => {
    const { view, aside, host } = sidebar();
    setSidebarPrefs({ hidden: ["limits"], order: ["tools", ...USAGE_SECTIONS.filter((item) => item !== "tools")], closed: ["context"] });
    expect(order(aside)[0]).toBe("tools");
    expect(aside.querySelector<HTMLElement>("[data-section='limits']")?.hidden).toBe(true);
    expect(aside.querySelector<HTMLDetailsElement>("[data-section='context']")?.open).toBe(false);
    setSidebarPrefs({ collapsed: true, width: 300 });
    expect(host.style.getPropertyValue("--usage-width")).toBe("36px");
    expect(aside.dataset.collapsed).toBe("true");
    setSidebarPrefs({ collapsed: false });
    expect(host.style.getPropertyValue("--usage-width")).toBe("300px");
    expect(JSON.parse(localStorage.getItem(SIDEBAR_PREFS_KEY) ?? "{}")).toMatchObject({ width: 300, hidden: ["limits"] });
    view.dispose();
  });

  it("moves a section from the settings panel", () => {
    const { view, aside } = sidebar();
    aside.querySelector<HTMLButtonElement>("button[aria-label='Настроить панель']")!.click();
    aside.querySelector<HTMLButtonElement>("[data-setting='tokens:↑']")!.click();
    expect(order(aside).slice(0, 2)).toEqual(["tokens", "context"]);
    const show = aside.querySelector<HTMLInputElement>("[data-setting='tools:show']")!;
    show.checked = false;
    show.dispatchEvent(new Event("change"));
    expect(aside.querySelector<HTMLElement>("[data-section='tools']")?.hidden).toBe(true);
    view.dispose();
  });
});
