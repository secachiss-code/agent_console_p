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
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
}

async function openExtensions(page: Page): Promise<void> {
  await page.getByRole("button", { name: "Настройки", exact: true }).click();
  await page.getByRole("button", { name: "Расширения" }).click();
}

async function startSession(page: Page, title: string): Promise<void> {
  await page.evaluate(() => { (document.activeElement as HTMLElement | null)?.blur(); });
  await page.getByRole("button", { name: /Новая сессия/ }).first().click();
  await page.getByRole("textbox", { name: /Название сессии/ }).fill(title);
  await page.getByRole("button", { name: /Создать сессию/ }).click();
  await page.locator(".client-session-button", { hasText: title }).click();
  const stop = page.getByRole("switch", { name: "Агент сессии", checked: true });
  if (!(await stop.isVisible())) await page.getByRole("switch", { name: "Агент сессии", checked: false }).click();
  await expect(stop).toBeEnabled({ timeout: 15_000 });
}

test("catalog, installation, changed file, beacon, finding", async ({ page }) => {
  test.setTimeout(120_000);
  await openPage(page);
  await startSession(page, "First");

  // Without analyzers nothing claims that the project is clean.
  await page.locator('.shell-tab[data-panel="index"]').click();
  const tab = page.locator('[data-tab="diagnostics"]');
  await expect(tab).toHaveAttribute("title", /Нет включённых проверок/);
  await tab.click();
  await expect(page.getByRole("button", { name: "Открыть расширения" })).toBeVisible();
  await page.getByRole("button", { name: "Открыть расширения" }).click();

  await expect(card(page, "marks")).toContainText("Tests · 1.0.0");
  await page.getByRole("searchbox", { name: "Поиск расширений" }).fill("marks");
  await expect(page.locator(".extension-card")).not.toHaveCount(0);
  await card(page, "marks").getByRole("button", { name: /Установить/ }).click();
  const enable = card(page, "marks").getByRole("checkbox", { name: /для текущего проекта/ });
  await enable.check();
  await expect(card(page, "marks").locator("dd", { hasText: "project" })).toHaveCount(1);
  await page.getByRole("button", { name: "Закрыть настройки" }).click();
  await expect(page.locator(".diag-item")).toHaveCount(1, { timeout: 15_000 });
  await expect(page.locator(".diag-list")).toContainText("app.py:1");
  const first = page.locator(".diag-item-open").first();
  await first.press("Enter");
  const inspector = page.locator(".diag-inspector:visible");
  await expect(inspector).toContainText("app.py");
  await page.getByRole("button", { name: "Настройки", exact: true }).click();
  await page.locator(".settings-dialog .settings-nav-item[data-section=appearance]").click();
  await page.locator(".settings-dialog [data-pref=theme] [data-value=ads]").click();
  await page.locator(".settings-dialog [data-pref=glass] [data-value=reduced]").click();
  await page.keyboard.press("Escape");
  await inspector.getByRole("button", { name: "Открыть код" }).click();
  const back = page.getByRole("button", { name: "‹ К замечанию" });
  await expect(back).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(inspector.locator("h3")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(first).toBeFocused();
  await page.getByRole("radio", { name: "Диаграмма" }).click();
  await expect(page.locator(".diag-chart-pick").first()).toBeVisible();
  await page.locator(".diag-chart-pick").first().press("Enter");
  await expect(page.getByRole("radio", { name: "Список", exact: true })).toBeChecked();
  await expect(page.locator(".diag-chips")).toBeVisible();
  await page.locator(".diag-chip-clear").click();
  await expect(first).toBeVisible();
  await page.getByRole("radio", { name: "Анализаторы" }).click();
  await page.locator(".diag-extra > summary").click();
  await page.getByRole("button", { name: "Сбросить точку сравнения" }).click();
  await page.getByRole("radio", { name: "Проблемы" }).click();
  await expect(page.locator(".diag-mark")).toHaveCount(0);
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
  await page.getByRole("switch", { name: "Агент сессии", checked: true }).click();
  await expect(page.getByRole("switch", { name: "Агент сессии", checked: false })).toBeEnabled();
  await expect(beacon(page, "problems")).toBeVisible();
  await beacon(page, "problems").focus();
  await page.keyboard.press("Enter");
  // The chart chosen above is the remembered view.
  await page.getByRole("radio", { name: "Список", exact: true }).click();
  await expect(page.locator(".diag-item")).toHaveCount(1);
  await expect(page.locator(".diag-list")).toContainText("new.py:1");
  await expect(tab).toHaveAttribute("title", /^Диагностика: 2\./);
  await page.screenshot({ path: "test-results/diagnostics.png" });

  writeFileSync(join(root, "new.py"), "y = 1\n");
  await expect(page.locator(".diag-item")).toHaveCount(0, { timeout: 15_000 });
  await expect(tab).toHaveAttribute("title", /^Диагностика: 1\./);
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
  await menu.getByRole("menuitem", { name: /^Запустить / }).first().click();
  await expect(row("First").getByRole("switch", { name: "Агент сессии", checked: true })).toBeEnabled({ timeout: 15_000 });
  await expect(row("Second").locator(".terminal-toolbar")).toHaveCount(0);
  // The open row stays in the page while the list is drawn again.
  await row("First").getByRole("switch", { name: "Агент сессии", checked: true }).focus();
  await expect(row("First")).toHaveAttribute("data-running", "true", { timeout: 10_000 });
  await expect(row("First").getByRole("switch", { name: "Агент сессии", checked: true })).toBeFocused();
  await row("First").click({ button: "right" });
  await menu.getByRole("menuitem", { name: "Остановить агента" }).click();
  await expect(row("First").getByRole("switch", { name: "Агент сессии", checked: false })).toBeEnabled({ timeout: 15_000 });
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
  await page.getByRole("button", { name: "Закрыть настройки" }).click();
  await page.locator(".client-session-button", { hasText: "Second" }).click();
  await expect(beacon(page, "failures")).toHaveAttribute("title", /Сбой проверки · 1/, { timeout: 15_000 });
  await expect(beacon(page, "problems")).toBeHidden();
  await page.screenshot({ path: "test-results/beacons.png" });
  await beacon(page, "failures").click();
  const list = page.locator(".diag-analyzers");
  await expect(list).toContainText("no licence");
  await expect(page.locator('[data-tab="diagnostics"]')).toHaveAttribute("title", /Часть файлов не проверена/);
  await list.getByRole("button", { name: /Повторить/ }).first().click();
  await expect(list).toContainText("no licence");
});

test("a check opens the card of its extension; closing returns to the check", async ({ page }) => {
  test.setTimeout(60_000);
  await openPage(page);
  await page.locator(".client-session-button", { hasText: "Second" }).click();
  await beacon(page, "failures").click();
  const diagnostics = page.locator(".diagnostics:visible");
  const problems = page.getByRole("radio", { name: "Проблемы", exact: true });
  const analyzers = page.getByRole("radio", { name: "Анализаторы", exact: true });
  await problems.click();
  await diagnostics.getByRole("radio", { name: "Все", exact: true }).click();
  await diagnostics.locator(".diag-filters summary").click();
  await diagnostics.getByLabel("Важность").selectOption("error");
  await diagnostics.getByLabel("Файл или папка").fill("src");
  await analyzers.click();
  const source = diagnostics.getByRole("button", { name: "Расширение broken в настройках" });
  await source.click();
  const dialog = page.getByRole("dialog", { name: "Настройки" });
  await expect(dialog.getByRole("button", { name: "Расширения" })).toHaveAttribute("aria-current", "true");
  await expect(card(page, "broken")).toBeInViewport();
  await expect(card(page, "broken").locator(":focus")).toHaveCount(1);
  await expect(card(page, "broken").locator(".extension-head")).toContainText("установлена");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(source).toBeFocused();
  // The view kept what the person had chosen; a retry is still at hand.
  await expect(diagnostics.getByRole("button", { name: /Повторить: Scan/ }).first()).toBeVisible();
  await problems.click();
  await expect(diagnostics.getByRole("radio", { name: "Все", exact: true })).toBeChecked();
  await expect(diagnostics.getByLabel("Важность")).toHaveValue("error");
  await expect(diagnostics.getByLabel("Файл или папка")).toHaveValue("src");
  await diagnostics.getByLabel("Файл или папка").fill("");
  await diagnostics.getByLabel("Важность").selectOption("");
});

test("the session menu runs every command from the keyboard", async ({ page }) => {
  test.setTimeout(90_000);
  await openPage(page);
  await page.evaluate(() => { (document.activeElement as HTMLElement | null)?.blur(); });
  await page.getByRole("button", { name: /Новая сессия/ }).first().click();
  await page.getByRole("textbox", { name: /Название сессии/ }).fill("Keys");
  await page.getByRole("button", { name: /Создать сессию/ }).click();
  const more = (title: string) => page.getByRole("button", { name: `Управление сессией ${title}` });
  const menu = page.getByRole("menu");
  const items = menu.getByRole("menuitem");
  const choose = async (title: string, item: string | RegExp): Promise<void> => {
    await more(title).focus();
    await page.keyboard.press("Enter");
    await expect(items.first()).toBeFocused();
    for (let step = 0; step < 8; step += 1) {
      const text = await page.evaluate(() => document.activeElement?.textContent ?? "");
      if (typeof item === "string" ? text === item : item.test(text)) break;
      await page.keyboard.press("ArrowDown");
    }
    await page.keyboard.press("Enter");
  };

  // Moving inside the menu, then leaving it by Escape and by Tab.
  await more("Keys").focus();
  await page.keyboard.press("ArrowDown");
  await expect(items.first()).toBeFocused();
  await page.keyboard.press("End");
  await expect(items.last()).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(items.first()).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(items.last()).toBeFocused();
  await page.keyboard.press("Home");
  await expect(items.first()).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(more("Keys")).toBeFocused();
  await page.keyboard.press(" ");
  await expect(items.first()).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(menu).toBeHidden();

  await choose("Keys", /^Запустить /);
  const row = (title: string) => page.locator(".client-session", { hasText: title });
  await expect(row("Keys")).toHaveAttribute("data-running", "true", { timeout: 15_000 });
  // A started agent takes the keyboard in its terminal.
  await expect(page.locator(".xterm-helper-textarea:focus")).toHaveCount(1);
  await choose("Keys", "Остановить агента");
  await expect(row("Keys")).toHaveAttribute("data-running", "false", { timeout: 15_000 });

  await choose("Keys", "Переименовать");
  await expect(page.getByRole("textbox", { name: "Название сессии" })).toBeFocused();
  await page.keyboard.press("Control+A");
  await page.keyboard.type("Keyboard");
  await page.keyboard.press("Enter");
  await expect(more("Keyboard")).toBeVisible();

  await choose("Keyboard", "В архив");
  await expect(row("Keyboard")).toHaveAttribute("data-status", "archived");
  await expect(page.locator(".client-sidebar :focus, aside :focus")).toHaveCount(1);
  await page.locator(".client-archived summary").click();
  await choose("Keyboard", "Восстановить");
  await expect(row("Keyboard")).not.toHaveAttribute("data-status", "archived");

  await choose("Keyboard", "Удалить…");
  await expect(items.last()).toHaveText("Удалить навсегда?");
  await expect(items.last()).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(row("Keyboard")).toHaveCount(0);
  // The focus moves to the nearest session or to "+", never to the page itself.
  expect(await page.evaluate(() => document.activeElement !== document.body)).toBe(true);
  await expect(page.locator("aside :focus")).toHaveCount(1);

  // The right click still opens the same menu.
  await row("Second").click({ button: "right" });
  await expect(menu).toBeVisible();
  await page.keyboard.press("Escape");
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
  await page.getByRole("button", { name: "Закрыть настройки" }).click();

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
