/**
 * D1–D2 against a real daemon: a lost RPC answer and a slow resolve.
 *
 * The page talks to the daemon through a proxy of its WebSockets. The first
 * ``web.ask`` reaches the daemon, only its answer is dropped and the socket
 * breaks; asking again sends the same request and the history holds one
 * question. Then ``web.resolve`` of a second conversation is held back while
 * the person switches to the first one: the clipboard and the opened site
 * still belong to the conversation the button was pressed in.
 */
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type WebSocketRoute } from "@playwright/test";
import { startDaemon } from "./web_daemon";

interface Rule { readonly method: string; readonly mode: "drop" | "delay"; ids: Set<number>; used: boolean }

test("a lost answer is asked again once; a slow resolve keeps its conversation", async ({ page, context }) => {
  test.setTimeout(120_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-web-retry-"));
  const opened = join(folder, "opened");
  const browser = join(folder, "browser");
  writeFileSync(browser, `#!/bin/sh\nfor last; do :; done\necho "$last" >> '${opened}'\n`);
  chmodSync(browser, 0o755);
  const daemon = await startDaemon(folder, browser);
  const asks: unknown[] = [];
  let rule: Rule | null = null;
  let release: (() => void) | null = null;
  await page.routeWebSocket(/\/ws/, (ws: WebSocketRoute) => {
    const server = ws.connectToServer();
    ws.onMessage((message) => {
      const call = parse(message);
      if (call?.method === "web.ask") asks.push(call.params?.request_id);
      if (rule !== null && !rule.used && call?.method === rule.method && typeof call.id === "number") {
        rule.ids.add(call.id);
      }
      server.send(message);
    });
    server.onMessage((message) => {
      const reply = parse(message);
      const current = rule;
      if (current !== null && typeof reply?.id === "number" && current.ids.has(reply.id)) {
        current.used = true;
        current.ids.delete(reply.id);
        if (current.mode === "drop") {
          void ws.close();
          return;
        }
        release = () => { ws.send(message); };
        return;
      }
      ws.send(message);
    });
  });
  try {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.goto(daemon.url);
    await expect(page.getByText("Готово", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Новая сессия/ }).first().click();
    await page.getByRole("textbox", { name: /Название сессии/ }).fill("Retry");
    await page.getByRole("button", { name: /Создать сессию/ }).click();
    await page.locator(".client-session-button", { hasText: "Retry" }).click();
    await page.locator('.shell-tab[data-panel="web"]').click();
    const panel = page.locator(".web-panel");
    const note = panel.locator(".web-note");
    const question = panel.getByLabel("Вопрос", { exact: true });
    const send = panel.getByRole("button", { name: "Скопировать и открыть сайт" });

    // D1: the daemon takes the question, the answer is lost with the connection.
    await panel.getByLabel("Сайт", { exact: true }).selectOption("perplexity");
    await question.fill("Первый вопрос");
    rule = { method: "web.ask", mode: "drop", ids: new Set(), used: false };
    await send.click();
    await expect.poll(() => rule?.used).toBe(true);
    await expect(page.getByText("Готово", { exact: true })).toBeVisible({ timeout: 15_000 });
    await expect(question).toHaveValue("Первый вопрос");
    await send.click();
    await expect(note).toContainText("Вопрос скопирован", { timeout: 15_000 });
    expect(asks).toHaveLength(2);
    expect(asks[1]).toBe(asks[0]);
    await expect(panel.locator(".web-list li")).toHaveCount(1);
    await expect(panel.locator(".web-message")).toHaveCount(1);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("Первый вопрос");

    // D2: a second conversation; its resolve waits while the person looks at the first.
    await panel.getByRole("button", { name: "+ Новый диалог" }).click();
    await panel.getByLabel("Сайт", { exact: true }).selectOption("gemini");
    await question.fill("Второй вопрос");
    rule = { method: "web.resolve", mode: "delay", ids: new Set(), used: false };
    await send.click();
    await expect.poll(() => rule?.used).toBe(true);
    await panel.locator(".web-list li", { hasText: "Первый вопрос" }).locator("button").first().click();
    await expect(panel.locator(".web-message").first()).toContainText("Первый вопрос");
    (release as (() => void) | null)?.();
    await expect(note).toContainText("Вопрос скопирован", { timeout: 15_000 });
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    expect(copied).toContain("Второй вопрос");
    expect(copied).not.toContain("Первый вопрос");
    const sites = readFileSync(opened, "utf8").trim().split("\n");
    expect(sites).toHaveLength(2);
    expect(sites[1]).toContain("gemini");
  } finally {
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});

function parse(message: string | Buffer): {
  id?: unknown; method?: string; params?: { request_id?: unknown };
} | null {
  if (typeof message !== "string") return null;
  try {
    return JSON.parse(message) as { id?: unknown; method?: string };
  } catch {
    return null;
  }
}
