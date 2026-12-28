/**
 * Several projects in one window, against a real daemon: the sidebar card, two side by side,
 * one tool with different settings, the limit, the warning and the closing.
 */
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";

const APP = resolve(import.meta.dirname, "../../../../..");
let daemon: ChildProcess;
let url = "";
let base = "";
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
  daemon = spawn(resolve(APP, "../.venv/bin/python"),
    [join(APP, "tests/e2e/project_state_daemon.py"), client, "--several"], {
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
      base = dirname(/"root": "([^"]+)"/.exec(text)?.[1] ?? "");
      url = /listening at (http:\S+)/.exec(text)?.[1] ?? "";
      if (url) ready();
    });
    daemon.once("exit", (code) => { fail(new Error(`the daemon exited with ${code}: ${text}`)); });
  });
  for (const name of ["second", "third"]) {
    mkdirSync(join(base, name));
    writeFileSync(join(base, name, "app.py"), "x = 1  # FIXME here\n");
  }
});

test.afterAll(async () => {
  if (daemon.exitCode === null) {
    const ended = new Promise((done) => daemon.once("exit", done));
    daemon.kill("SIGTERM");
    await ended;
  }
  if (bundle) rmSync(bundle, { recursive: true, force: true });
});

const pane = (page: Page, name: string) => page.getByRole("region", { name: `Проект ${name}` });
/** The row of another open project in the sidebar of the visible one. */
const row = (page: Page, name: string) => page.locator(".project-pane:visible .project-other")
  .filter({ has: page.getByRole("button", { name: `Перейти в проект ${name}` }) });
const goTo = (page: Page, name: string) =>
  row(page, name).getByRole("button", { name: /Перейти/ }).click();

async function openFolder(page: Page, path: string): Promise<void> {
  await page.locator(".project-open:visible").first().click();
  const menu = page.locator(".project-menu:visible");
  await menu.getByRole("textbox", { name: "Папка проекта" }).fill(path);
  await menu.getByRole("button", { name: "Открыть", exact: true }).click();
}

async function startAgent(page: Page, scope: Locator, title: string): Promise<void> {
  await scope.getByRole("button", { name: "Новая сессия" }).first().click();
  await scope.getByRole("textbox", { name: /Название сессии/ }).fill(title);
  await scope.getByRole("button", { name: /Создать сессию/ }).click();
  await scope.getByRole("switch", { name: "Агент сессии", checked: false }).click();
  await expect(scope.locator(".xterm-rows")).toContainText("agent ready", { timeout: 15_000 });
}

test("two projects work side by side and survive a reload", async ({ page }) => {
  test.setTimeout(120_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.setViewportSize({ width: 1500, height: 850 });
  await page.goto(url);
  await startAgent(page, pane(page, "project"), "Alpha");
  await openFolder(page, join(base, "second"));
  await expect(pane(page, "second")).toBeVisible();
  await startAgent(page, pane(page, "second"), "Beta");
  await expect(pane(page, "project")).toBeHidden();

  // The third one does not fit, and the window stays where it was.
  await openFolder(page, join(base, "third"));
  await expect(page.locator(".project-menu-error:visible")).toContainText("Открыто проектов: 2");
  await page.keyboard.press("Escape");
  await expect(page.locator(".project-pane:visible .project-other")).toHaveCount(1);
  await page.screenshot({ path: "test-results/project-card.png" });

  // Find an open project by name, then deliberately choose the second pane.
  const second = pane(page, "second");
  await second.locator(".project-open").click();
  const search = second.locator(".project-menu-open input");
  await expect(search).toBeFocused();
  await search.fill("PROJ");
  await expect(second.locator(".project-menu-pick")).toHaveCount(1);
  await search.press("ArrowDown");
  await expect(second.locator(".project-menu-pick")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(pane(page, "project")).toBeVisible();
  await pane(page, "project").locator(".project-open").click();
  await page.locator(".project-menu-side:visible").click();
  await expect(second).toBeVisible();
  await pane(page, "project").locator(".project-side").click();
  await expect(second).toBeHidden();
  await goTo(page, "second");

  await goTo(page, "project");
  await expect(pane(page, "project")).toBeVisible();
  await expect(pane(page, "second")).toBeHidden();
  await expect(page.locator(".workbench-bar, [role=tablist]")).toHaveCount(0);
  await pane(page, "project").locator('.shell-tab[data-panel="index"]').click();
  await page.locator(".project-side:visible").click();
  for (const name of ["project", "second"]) await expect(pane(page, name)).toBeVisible();
  await expect(pane(page, "second").locator(".xterm-rows")).toContainText("agent ready");
  await expect(pane(page, "second").getByText("Alpha")).toHaveCount(0);
  await page.screenshot({ path: "test-results/side-by-side.png" });

  // One installed tool, two choices.
  for (const name of ["project", "second"]) {
    await pane(page, name).getByRole("button", { name: "Настройки", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Настройки" });
    await expect(dialog.getByRole("heading")).toContainText(name);
    await dialog.getByRole("button", { name: "Расширения" }).click();
    const card = dialog.locator('.extension-card[data-extension="marks"]');
    if (name === "project") {
      await card.getByRole("button", { name: /Установить/ }).click();
      await card.getByRole("checkbox", { name: /для текущего проекта/ }).check();
      await expect(card.locator("dd", { hasText: /^project$/ })).toHaveCount(1);
    } else {
      await expect(card.getByRole("checkbox", { name: /для текущего проекта/ })).not.toBeChecked();
      await card.getByRole("button", { name: /Удалить/ }).click();
      await expect(card.locator(".extension-confirm")).toContainText("включены в проектах: project");
      await page.screenshot({ path: "test-results/shared-tool.png" });
      await card.getByRole("button", { name: "Отмена" }).click();
    }
    await dialog.getByRole("button", { name: "Закрыть настройки" }).click();
  }
  await expect(pane(page, "project").locator('[data-tab="diagnostics"]'))
    .toContainText("Диагностика⚠ 1", { timeout: 15_000 });

  await page.reload();
  for (const name of ["project", "second"]) await expect(pane(page, name)).toBeVisible();
  await expect(pane(page, "project").locator('.shell-tab[data-panel="index"]'))
    .toHaveAttribute("aria-pressed", "true");
  await expect(pane(page, "second").locator(".xterm-rows")).toContainText("agent ready");

  // The pair needs 2 × 561 px and the divider of the pane area; narrower, one pane stays.
  const kept = await page.evaluate(() => document.querySelectorAll(".xterm").length);
  for (const [width, count] of [[1122, 1], [1123, 2], [800, 1], [1500, 2]] as const) {
    await page.setViewportSize({ width, height: 850 });
    await expect(page.locator(".project-pane:visible")).toHaveCount(count);
    if (width === 800) await page.screenshot({ path: "test-results/narrow.png" });
  }
  // Hiding a pane keeps its client: no terminal was built again.
  expect(await page.evaluate(() => document.querySelectorAll(".xterm").length)).toBe(kept);
  await expect(pane(page, "second").locator(".xterm-rows")).toContainText("agent ready");
  await expect(pane(page, "project").locator('.shell-tab[data-panel="index"]'))
    .toHaveAttribute("aria-pressed", "true");
  expect(errors).toEqual([]);
});

test("a busy project asks first; another window closes it; it opens again", async ({ page, context }) => {
  test.setTimeout(90_000);
  await page.goto(url);
  const other = await context.newPage();
  await other.goto(url);
  // A new window starts in the project opened last: its own row closes it too.
  const closer = other.getByRole("button", { name: "Закрыть проект second" });
  await closer.click();
  const ask = other.getByRole("dialog", { name: "Закрыть проект?" });
  await ask.getByRole("button", { name: "Отмена" }).click();
  await closer.click();
  await ask.getByRole("button", { name: "Закрыть проект" }).click();
  await expect(pane(other, "second")).toHaveCount(0, { timeout: 15_000 });
  await expect(pane(other, "project")).toBeVisible();
  await expect(pane(page, "second")).toHaveCount(0);
  await page.getByRole("button", { name: "Открыть снова" }).click();
  await expect(pane(page, "second")).toBeVisible();
  await expect(pane(page, "second").getByRole("button", { name: "Beta", exact: true })).toBeVisible();
});

test("an unused project warns, stays on request and closes by itself", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto(url);
  await goTo(page, "project");
  const second = row(page, "second");
  const keep = second.getByRole("button", { name: "Оставить открытым" });
  await expect(keep).toBeVisible({ timeout: 25_000 });
  await expect(second).toContainText(/закроется через 0:0\d/);
  await page.screenshot({ path: "test-results/warning.png" });
  await keep.click();
  await expect(keep).toHaveCount(0);
  await expect(keep).toBeVisible({ timeout: 25_000 });
  await expect(second).toHaveCount(0, { timeout: 20_000 });
  await expect(page.locator(".workbench-notes")).toContainText("«second» закрыт");
  // The agent of the first project keeps it open without any action.
  await expect(pane(page, "project")).toBeVisible();
  await page.locator(".project-open:visible").first().click();
  await page.screenshot({ path: "test-results/project-list.png" });
  await page.locator('.project-menu-item[data-state="closed"]').first()
    .locator(".project-menu-pick").click();
  await expect(pane(page, "second")).toBeVisible();
});

test("session modes keep panels and Markdown drafts separate", async ({ page }) => {
  await page.goto(url);
  const scope = page.locator(".project-pane:visible").first();
  await scope.locator('.session-modes [data-mode="docs"]').click();
  await scope.locator(".project-add").click();
  await scope.getByRole("textbox", { name: /Название сессии/ }).fill("Guide");
  await scope.getByRole("button", { name: /Создать сессию/ }).click();
  const editor = scope.locator(".document-editor");
  await expect(editor).toBeVisible();
  const tab = (id: string) => scope.locator(`.shell-tab[data-panel="${id}"]`);
  await editor.fill("# Руководство");
  await scope.locator(".document-toolbar button").first().click();
  await expect(scope.locator(".document-preview h1")).toHaveText("Руководство");
  await tab("plan").click();
  await scope.locator('.session-modes [data-mode="code"]').click();
  await expect(scope.locator(".client-session-button", { hasText: "Guide" })).toHaveCount(0);
  await scope.locator('.session-modes [data-mode="docs"]').click();
  await expect(tab("plan")).toHaveAttribute("aria-pressed", "true");
  await expect(scope.locator(".sidebar-workspace .shell-tab")).toHaveCount(2);
  await tab("document").click();
  await page.reload();
  await expect(editor).toHaveValue("# Руководство");
  await scope.locator(".client-session-more").first().click();
  await scope.locator(".session-menu-item", { hasText: "Перенести в «Код»" }).click();
  await expect(tab("terminal")).toHaveAttribute("aria-pressed", "true");
  await expect(tab("document")).toBeHidden();
});
