/**
 * The project state in a real browser, against a real daemon, sandbox and catalog.
 *
 * ACONSOLE_E2E_SITE (an unpacked wheel) and ACONSOLE_E2E_CLIENT (its bundle) run the
 * same scenario on a built candidate; without them it uses the checkout.
 */
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const APP = resolve(import.meta.dirname, "../../../../..");
const PYTHON = resolve(APP, "../.venv/bin/python");

let daemon: ChildProcess;
let url = "";
let root = "";
let bundle = "";

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  test.setTimeout(90_000);
  let client = process.env["ACONSOLE_E2E_CLIENT"];
  if (client === undefined) {
    client = bundle = mkdtempSync(join(tmpdir(), "aconsole-client-"));
    execFileSync("node_modules/.bin/vite", ["build", "--outDir", bundle, "--emptyOutDir"],
      { cwd: resolve(import.meta.dirname, "../.."), stdio: "ignore" });
  }
  daemon = spawn(PYTHON, [join(APP, "tests/e2e/project_state_daemon.py"), client], {
    stdio: ["pipe", "pipe", "inherit"],
    env: {
      ...process.env, PYTHON_GIL: "0", LD_LIBRARY_PATH: "",
      PYTHONPATH: process.env["ACONSOLE_E2E_SITE"] ?? join(APP, "src"),
    },
  });
  await new Promise<void>((ready, fail) => {
    let text = "";
    daemon.stdout?.on("data", (chunk: Buffer) => {
      text += chunk.toString();
      root = /"root": "([^"]+)"/.exec(text)?.[1] ?? "";
      url = /listening at (http:\S+)/.exec(text)?.[1] ?? "";
      if (url) ready();
    });
    daemon.once("exit", (code) => { fail(new Error(`the daemon exited with ${code}: ${text}`)); });
  });
});

test.afterAll(async () => {
  if (daemon.exitCode === null) {
    const ended = new Promise((done) => daemon.once("exit", done));
    daemon.kill("SIGTERM");
    await ended;
  }
  if (bundle) rmSync(bundle, { recursive: true, force: true });
});

const beacon = (page: Page, name: string) => page.locator(`.project-beacon[data-beacon="${name}"]`);
const card = (page: Page, id: string) => page.locator(`.extension-card[data-extension="${id}"]`);

async function openPage(page: Page): Promise<void> {
  await page.goto(url);
  await expect(page.getByText("Ready", { exact: true })).toBeVisible();
}

async function openExtensions(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Extensions" }).click();
}

async function startSession(page: Page, title: string): Promise<void> {
  await page.evaluate(() => { (document.activeElement as HTMLElement | null)?.blur(); });
  await page.getByRole("button", { name: /New session/ }).first().click();
  await page.getByRole("textbox", { name: /title/i }).fill(title);
  await page.getByRole("button", { name: /Create/ }).click();
  await page.locator(".client-session-button", { hasText: title }).click();
  const stop = page.getByRole("button", { name: "Stop agent" });
  if (!(await stop.isVisible())) await page.getByRole("button", { name: "Start agent" }).click();
  await expect(stop).toBeEnabled({ timeout: 15_000 });
}

test("catalog, installation, changed file, beacon, finding", async ({ page }) => {
  test.setTimeout(120_000);
  await openPage(page);
  await startSession(page, "First");

  // Without analyzers nothing claims that the project is clean.
  await page.locator('.shell-tab[data-panel="index"]').click();
  const tab = page.locator('[data-tab="diagnostics"]');
  await expect(tab).toContainText("Нет включённых проверок");
  await tab.click();
  await page.getByRole("button", { name: "Открыть расширения" }).click();

  await expect(card(page, "marks")).toContainText("Tests · 1.0.0");
  await page.getByRole("searchbox", { name: "Поиск расширений" }).fill("marks");
  await expect(page.locator(".extension-card")).not.toHaveCount(0);
  await card(page, "marks").getByRole("button", { name: /Установить/ }).click();
  const enable = card(page, "marks").getByRole("checkbox", { name: /для текущего проекта/ });
  await enable.check();
  await expect(card(page, "marks").locator("dd", { hasText: "project" })).toHaveCount(1);
  await page.getByRole("button", { name: "Close settings" }).click();
  await expect(page.locator(".diagnostics-list > li")).toHaveCount(1, { timeout: 15_000 });
  await expect(page.locator(".diagnostics-list")).toContainText("app.py:1");
  await page.getByRole("button", { name: "Сбросить точку сравнения" }).click();
  await expect(page.locator(".diagnostics-mark")).toHaveCount(0);
  await page.locator('.shell-tab[data-panel="terminal"]').click();
  await expect(beacon(page, "problems")).toBeHidden();

  // A changed file lights the beacon without moving the focus.
  await page.locator(".xterm-helper-textarea").focus();
  writeFileSync(join(root, "new.py"), "y = 1  # FIXME! broken\n");
  await expect(beacon(page, "problems")).toHaveAttribute("title", /Проблемы · 1/, { timeout: 15_000 });
  await expect(beacon(page, "problems")).toHaveAttribute("data-level", "error");
  await expect(page.locator(".xterm-helper-textarea")).toBeFocused();

  // The second session starts from the present state: the project is the same, the count is not.
  await startSession(page, "Second");
  await expect(page.locator(".project-beacon-note")).not.toHaveAttribute("title", /Нет базы|Нет связи/);
  await expect(beacon(page, "problems")).toBeHidden();
  await page.locator(".client-session-button", { hasText: "First" }).click();
  await expect(beacon(page, "problems")).toHaveAttribute("title", /Проблемы · 1/);

  // The beacon works from the keyboard and leads to the new finding only.
  await page.getByRole("button", { name: "Stop agent" }).click();
  await expect(page.getByRole("button", { name: "Start agent" })).toBeEnabled();
  await expect(beacon(page, "problems")).toBeVisible();
  await beacon(page, "problems").focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".diagnostics-list > li")).toHaveCount(1);
  await expect(page.locator(".diagnostics-list")).toContainText("new.py:1");
  await expect(tab).toContainText("Диагностика · 2");
  await page.screenshot({ path: "test-results/diagnostics.png" });

  writeFileSync(join(root, "new.py"), "y = 1\n");
  await expect(page.locator(".diagnostics-list > li")).toHaveCount(0, { timeout: 15_000 });
  await expect(tab).toContainText("Диагностика · 1");
});

test("the terminal fills the workspace; the agent is run from the session row and its menu", async ({ page }) => {
  test.setTimeout(60_000);
  await openPage(page);
  const row = (title: string) => page.locator(".client-session", { hasText: title });
  await page.locator(".client-session-button", { hasText: "Second" }).click();
  await expect(row("Second").locator(".terminal-toolbar")).toBeVisible();
  await expect(page.locator(".terminal-toolbar")).toHaveCount(1);
  await expect(page.locator(".terminal-toolbar button")).toHaveCount(1);
  const panels = await page.locator(".shell-panels").boundingBox();
  const screen = await page.locator(".session-terminal").boundingBox();
  expect(Math.abs((panels?.height ?? 0) - (screen?.height ?? 1))).toBeLessThan(3);
  expect(Math.abs((panels?.width ?? 0) - (screen?.width ?? 1))).toBeLessThan(3);

  // A right click on another session starts its agent and opens it.
  await row("First").click({ button: "right" });
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  await page.screenshot({ path: "test-results/session-menu.png" });
  await menu.getByRole("menuitem", { name: /^Start / }).first().click();
  await expect(row("First").getByRole("button", { name: "Stop agent" })).toBeEnabled({ timeout: 15_000 });
  await expect(row("Second").locator(".terminal-toolbar")).toHaveCount(0);
  // The open row stays in the page while the list is drawn again.
  await row("First").getByRole("button", { name: "Stop agent" }).focus();
  await expect(row("First")).toHaveAttribute("data-running", "true", { timeout: 10_000 });
  await expect(row("First").getByRole("button", { name: "Stop agent" })).toBeFocused();
  await row("First").click({ button: "right" });
  await menu.getByRole("menuitem", { name: "Stop agent" }).click();
  await expect(row("First").getByRole("button", { name: "Start agent" })).toBeEnabled({ timeout: 15_000 });
  // An agent stopped on request is not a failure.
  await expect(row("First").locator('[data-mark="agent"]')).toBeHidden();
});

test("a broken analyzer has its own beacon and a retry", async ({ page }) => {
  test.setTimeout(60_000);
  await openPage(page);
  await openExtensions(page);
  await card(page, "broken").getByRole("button", { name: /Установить/ }).click();
  await card(page, "broken").getByRole("checkbox", { name: /для текущего проекта/ }).check();
  await page.screenshot({ path: "test-results/extensions.png" });
  await page.getByRole("button", { name: "Close settings" }).click();
  await page.locator(".client-session-button", { hasText: "Second" }).click();
  await expect(beacon(page, "failures")).toHaveAttribute("title", /Сбой проверки · 1/, { timeout: 15_000 });
  await expect(beacon(page, "problems")).toBeHidden();
  await page.screenshot({ path: "test-results/beacons.png" });
  await beacon(page, "failures").click();
  const list = page.locator(".diagnostics-list");
  await expect(list).toContainText("no licence");
  await expect(page.locator('[data-tab="diagnostics"]')).toContainText("Часть файлов не проверена");
  await list.getByRole("button", { name: /Повторить/ }).first().click();
  await expect(list).toContainText("no licence");
});

test("without the catalog the installed tools work; without the daemon the last state stays", async ({ page }) => {
  test.setTimeout(60_000);
  await openPage(page);
  daemon.stdin?.write("catalog off\n");
  await openExtensions(page);
  await page.getByRole("button", { name: "Обновить каталог" }).click();
  await expect(page.getByText(/Показан сохранённый список от/)).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Установленные" }).click();
  await expect(page.locator(".extension-card")).toHaveCount(2);
  await card(page, "broken").getByRole("button", { name: /Удалить/ }).click();
  await expect(card(page, "broken").locator(".extension-confirm")).toContainText("включены в проектах");
  await page.getByRole("button", { name: "Удалить пакет" }).click();
  await expect(page.locator(".extension-card")).toHaveCount(1);
  await page.getByRole("button", { name: "Close settings" }).click();

  await page.locator(".client-session-button", { hasText: "Second" }).click();
  writeFileSync(join(root, "offline.py"), "z = 1  # FIXME\n");
  await expect(beacon(page, "problems")).toHaveAttribute("title", /Проблемы · 1/, { timeout: 15_000 });
  await expect(beacon(page, "problems")).toHaveAttribute("data-level", "warning");
  const ended = new Promise((done) => daemon.once("exit", done));
  daemon.kill("SIGTERM");
  await ended;
  await expect(page.locator(".project-beacon-note")).toHaveAttribute("title", /Нет связи · состояние на/);
  await expect(beacon(page, "problems")).toHaveAttribute("title", /Проблемы · 1/);
});
