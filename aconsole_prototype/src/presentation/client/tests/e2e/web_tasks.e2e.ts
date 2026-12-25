/** A question for a browser account in a real page, against a real daemon and a fake browser. */
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { startDaemon } from "./web_daemon";

test("without the companion a conversation works through the clipboard", async ({ page, context }) => {
  test.setTimeout(120_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-web-"));
  const opened = join(folder, "opened");
  const browser = join(folder, "browser");
  writeFileSync(browser, `#!/bin/sh\nfor last; do :; done\necho "$last" >> '${opened}'\n`);
  chmodSync(browser, 0o755);
  const daemon = await startDaemon(folder, browser);
  try {
    const { url } = daemon;
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.goto(url);
    await expect(page.getByText("Готово", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Новая сессия/ }).first().click();
    await page.getByRole("textbox", { name: /Название сессии/ }).fill("Web work");
    await page.getByRole("button", { name: /Создать сессию/ }).click();
    await page.locator(".client-session-button", { hasText: "Web work" }).click();
    const tab = page.locator('.shell-tab[data-panel="web"]');
    await tab.click();
    const panel = page.locator(".web-panel");
    const note = panel.locator(".web-note");

    await panel.getByText("Сайты и режимы в ваших аккаунтах").click();
    await panel.getByLabel("Perplexity: Deep Research").selectOption("no");
    await panel.getByLabel("Сайт", { exact: true }).selectOption("perplexity");
    await expect(panel.getByLabel("Режим", { exact: true })).toContainText("Deep Research — недоступен");
    await panel.locator(".web-kit > summary").click();
    await panel.getByLabel("Обзор технологии").check();
    await expect(panel.locator(".web-kit > summary")).toContainText("Скиллы: Обзор технологии");
    const question = panel.getByLabel("Вопрос", { exact: true });
    await question.fill("Сравнить очереди");

    // What was typed survives a reload before it is sent.
    await page.reload();
    await expect(page.getByText("Готово", { exact: true })).toBeVisible();
    if (!await panel.isVisible()) await tab.click();
    await expect(question).toHaveValue("Сравнить очереди");
    await expect(panel.getByLabel("Сайт", { exact: true })).toHaveValue("perplexity");

    await panel.getByRole("button", { name: "Скопировать и открыть сайт" }).click();
    await expect(note).toContainText("Вопрос скопирован");
    expect(readFileSync(opened, "utf8")).toBe("https://www.perplexity.ai/\n");
    const sent = await page.evaluate(() => navigator.clipboard.readText());
    expect(sent).toContain("# Обзор технологии");
    expect(sent).toMatch(/## Задача\s+Сравнить очереди$/);
    await expect(panel.locator(".web-list li")).toContainText("нужны вы: отправьте вопрос на сайте");
    // The person sends it and says so; the question is not taken for sent by itself.
    await panel.locator(".web-fixes").getByRole("button", { name: "Вопрос ушёл" }).click();
    await expect(panel.locator(".web-list li")).toContainText("ждёт ответа");

    // A copied page: the plain text has no address, the HTML has.
    await page.evaluate(() => navigator.clipboard.write([new ClipboardItem({
      "text/plain": new Blob(["Брать NATS [1]"], { type: "text/plain" }),
      "text/html": new Blob(['<p>Брать NATS <a href="https://nats.io/">NATS docs</a></p>'],
        { type: "text/html" }),
    })]));
    await panel.getByText("Вставить ответ вручную").click();
    await panel.getByLabel("Текст ответа").focus();
    await page.keyboard.press("ControlOrMeta+V");
    await panel.getByLabel("Ссылка на диалог").fill("https://elsewhere.dev/1");
    await panel.getByRole("button", { name: "Добавить ответ" }).click();
    await expect(note).toContainText("сайт этой платформы");
    await expect(panel.getByLabel("Текст ответа")).toHaveValue("Брать NATS [1]");
    await panel.getByLabel("Ссылка на диалог").fill("https://www.perplexity.ai/search/1");
    await panel.getByRole("button", { name: "Добавить ответ" }).click();
    await expect(panel.locator(".web-message")).toHaveText([/Сравнить очереди/, /Брать NATS/]);

    // The next question goes to the same conversation and without the skill.
    await question.fill("А цена?");
    await question.press("Enter");
    await expect(note).toContainText("Вопрос скопирован");
    expect(readFileSync(opened, "utf8")).toBe("https://www.perplexity.ai/\nhttps://www.perplexity.ai/search/1\n");
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe("А цена?");
    await expect(panel.locator(".web-message")).toHaveCount(3);
    await expect(panel.locator(".web-list li")).toHaveCount(1);

    // A concept appears only when it is asked for.
    await page.locator('.shell-tab[data-panel="concepts"]').click();
    const concepts = page.locator('section[data-panel="concepts"]');
    await expect(concepts.getByText("Концепций пока нет", { exact: false })).toBeVisible();
    await tab.click();
    await panel.getByRole("button", { name: "Сохранить как концепт" }).click();
    await expect(note).toContainText("Сравнить очереди · Perplexity");
    await page.locator('.shell-tab[data-panel="concepts"]').click();
    await expect(concepts.locator(".concept-head h3")).toContainText("Сравнить очереди · Perplexity");
    await expect(concepts.locator('a[href="https://nats.io/"]')).toHaveCount(1);
    expect(existsSync(join(folder, "data", "aconsole", "browser"))).toBe(true);
  } finally {
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});
