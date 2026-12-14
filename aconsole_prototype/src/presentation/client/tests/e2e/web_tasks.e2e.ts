/** A task for a browser account in a real page, against a real daemon and a fake browser. */
import { execFileSync, spawn } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { expect, test } from "@playwright/test";

const APP = resolve(import.meta.dirname, "../../../../..");

test("a task is prepared, handed to the site and its answer is kept", async ({ page, context }) => {
  test.setTimeout(120_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-web-"));
  const opened = join(folder, "opened");
  const browser = join(folder, "browser");
  writeFileSync(browser, `#!/bin/sh\nfor last; do :; done\necho "$last" >> '${opened}'\n`);
  chmodSync(browser, 0o755);
  let client = process.env["ACONSOLE_E2E_CLIENT"];
  if (client === undefined) {
    client = join(folder, "client");
    execFileSync("node_modules/.bin/vite", ["build", "--outDir", client, "--emptyOutDir"],
      { cwd: resolve(import.meta.dirname, "../.."), stdio: "ignore" });
  }
  const daemon = spawn(resolve(APP, "../.venv/bin/python"),
    [join(APP, "tests/e2e/project_state_daemon.py"), client], {
      stdio: ["pipe", "pipe", "inherit"],
      env: {
        ...process.env, PYTHON_GIL: "0", LD_LIBRARY_PATH: "", DISPLAY: ":0",
        ACONSOLE_WEB_BROWSER: browser, XDG_DATA_HOME: join(folder, "data"),
        PYTHONPATH: process.env["ACONSOLE_E2E_SITE"] ?? join(APP, "src"),
      },
    });
  try {
    const url = await new Promise<string>((ready, fail) => {
      let output = "";
      daemon.stdout.on("data", (chunk: Buffer) => {
        output += chunk.toString();
        const address = /listening at (http:\S+)/.exec(output)?.[1];
        if (address) ready(address);
      });
      daemon.once("exit", (code) => { fail(new Error(`Daemon exited with ${code}: ${output}`)); });
    });
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.goto(url);
    await expect(page.getByText("Ready", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /New session/ }).first().click();
    await page.getByRole("textbox", { name: /title/i }).fill("Web work");
    await page.getByRole("button", { name: /Create/ }).click();
    await page.locator(".client-session-button", { hasText: "Web work" }).click();
    const tab = page.locator('.shell-tab[data-panel="web"]');
    await tab.click();
    const panel = page.locator(".web-panel");
    const note = panel.locator(".web-note");

    await panel.getByText("Сайты и режимы в ваших аккаунтах").click();
    await panel.getByLabel("Perplexity: Deep Research").selectOption("no");
    await panel.getByLabel("Сайт", { exact: true }).selectOption("perplexity");
    await expect(panel.getByLabel("Режим", { exact: true })).toContainText("Deep Research — недоступен");
    await panel.getByLabel("Скилл", { exact: true }).selectOption("tech-overview");
    const goal = panel.getByLabel("Задача", { exact: true });
    await goal.fill("Сравнить очереди");

    // What was typed survives a reload before it is saved.
    await page.reload();
    await expect(page.getByText("Ready", { exact: true })).toBeVisible();
    if (!await panel.isVisible()) await tab.click();
    await expect(goal).toHaveValue("Сравнить очереди");
    await expect(panel.getByLabel("Сайт", { exact: true })).toHaveValue("perplexity");

    await panel.getByRole("button", { name: "Скопировать и открыть сайт" }).click();
    await expect(note).toContainText("Текст скопирован");
    expect(readFileSync(opened, "utf8")).toBe("https://www.perplexity.ai/\n");
    const sent = await page.evaluate(() => navigator.clipboard.readText());
    expect(sent).toContain("# Обзор технологии");
    expect(sent).toMatch(/## Задача\s+Сравнить очереди$/);
    await expect(panel.locator(".web-list li")).toContainText("ждёт ответа");

    // A copied page: the plain text has no address, the HTML has.
    await page.evaluate(() => navigator.clipboard.write([new ClipboardItem({
      "text/plain": new Blob(["Брать NATS [1]"], { type: "text/plain" }),
      "text/html": new Blob(['<p>Брать NATS <a href="https://nats.io/">NATS docs</a></p>'],
        { type: "text/html" }),
    })]));
    await panel.getByLabel("Текст ответа").focus();
    await page.keyboard.press("ControlOrMeta+V");
    await panel.getByLabel("Ссылка на диалог").fill("https://elsewhere.dev/1");
    await panel.getByRole("button", { name: "Сохранить ответ в проект" }).click();
    await expect(note).toContainText("сайт этой платформы");
    await expect(panel.getByLabel("Текст ответа")).toHaveValue("Брать NATS [1]");
    await panel.getByLabel("Ссылка на диалог").fill("https://www.perplexity.ai/search/1");
    if (process.env["ACONSOLE_SHOTS"]) await page.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/web.png` });
    await panel.getByRole("button", { name: "Сохранить ответ в проект" }).click();
    await expect(note).toContainText("Ответ сохранён");
    await expect(panel.locator(".web-list li")).toContainText("ответ сохранён");
    if (process.env["ACONSOLE_SHOTS"]) {
      await page.setViewportSize({ width: 800, height: 900 });
      await page.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/web-narrow.png` });
      await page.setViewportSize({ width: 1280, height: 720 });
    }

    await page.locator('.shell-tab[data-panel="concepts"]').click();
    const concepts = page.locator('section[data-panel="concepts"]');
    await expect(concepts).toContainText("Брать NATS");
    await expect(concepts.locator('a[href="https://nats.io/"]')).toHaveCount(1);
    expect(existsSync(join(folder, "data", "aconsole", "browser"))).toBe(true);
  } finally {
    if (daemon.exitCode === null && daemon.signalCode === null) {
      const ended = new Promise((done) => daemon.once("exit", done));
      daemon.kill("SIGTERM");
      await ended;
    }
    rmSync(folder, { recursive: true, force: true });
  }
});
