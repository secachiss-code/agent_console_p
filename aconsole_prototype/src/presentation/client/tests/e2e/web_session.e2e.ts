/** Web as a session of the project, next to the sessions of agents. */
import { chmodSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { startDaemon } from "./web_daemon";

test("a Web session is created with + and keeps its dialog in the list of sessions", async ({ page, context }) => {
  test.setTimeout(60_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-web-session-"));
  const browser = join(folder, "browser");
  writeFileSync(browser, "#!/bin/sh\nexit 0\n");
  chmodSync(browser, 0o755);
  const daemon = await startDaemon(folder, browser);
  try {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.goto(daemon.url);
    await expect(page.getByText("Готово", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Новая сессия/ }).first().click();
    const dialog = page.locator(".session-dialog");
    await dialog.getByLabel("Агент", { exact: true }).selectOption({ label: "Web — сайты в вашем браузере" });
    if (process.env["ACONSOLE_E2E_SHOTS"]) await page.screenshot({ path: join(process.env["ACONSOLE_E2E_SHOTS"], "create.png") });
    await dialog.getByRole("button", { name: "Создать сессию" }).click();

    const row = page.locator('.client-session[data-web="true"]');
    await expect(row).toContainText("Новый веб-диалог");
    await expect(row).toHaveAttribute("data-active", "true");
    const panel = page.locator(".web-panel");
    await expect(panel).toBeVisible();
    await expect(page.locator('.shell-tab[data-panel="terminal"]')).toBeHidden();
    await expect(page.locator('.shell-tab[data-panel="web"]')).toHaveText("Диалог");

    await panel.getByLabel("Сайт", { exact: true }).selectOption("perplexity");
    await panel.getByLabel("Вопрос", { exact: true }).fill("Сравнить очереди");
    await panel.getByRole("button", { name: "Скопировать и открыть сайт" }).click();
    await expect(row.locator(".client-session-button")).toHaveText("Сравнить очереди");
    await expect(row.locator(".client-session-meta")).toContainText("Web · Perplexity · нужны вы");
    await expect(row).toHaveAttribute("data-waiting", "true");

    if (process.env["ACONSOLE_E2E_SHOTS"]) await page.screenshot({ path: join(process.env["ACONSOLE_E2E_SHOTS"], "session.png") });

    // The dialog comes back with its session after a reload.
    await page.reload();
    await expect(panel.locator(".web-message")).toHaveText([/Сравнить очереди/]);
    await expect(row.locator(".client-session-meta")).toContainText("Perplexity");
  } finally {
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});
