/**
 * The Tokens panel against a real daemon: a day on the chart, a model filter, a table row,
 * its events, sorting, the keyboard, a refresh that keeps the slice, and reset.
 */
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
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
  daemon = spawn(PYTHON, [join(APP, "tests/e2e/project_state_daemon.py"), client, "--bundled"], {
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

interface Spend { agent: string; model: string; days_ago: number; fresh: number; cache_read: number; output: number; plan_id?: string; plan_node_id?: string; attempt_no?: number }

function seed(title: string, rows: readonly Spend[]): void {
  execFileSync(PYTHON, [join(APP, "tests/e2e/usage_seed.py"), join(dirname(root), "data"), title,
    JSON.stringify(rows)], { env: { ...process.env, LD_LIBRARY_PATH: "" } });
}

const tile = (page: Page, name: string) =>
  page.locator(".usage-tile", { has: page.locator(".usage-tile-name", { hasText: name }) })
    .locator("strong");

async function createSession(page: Page, title: string): Promise<void> {
  await page.getByRole("button", { name: /Новая сессия/ }).first().click();
  await page.getByRole("textbox", { name: /Название сессии/ }).fill(title);
  await page.getByRole("button", { name: /Создать сессию/ }).click();
  await page.locator(".client-session-button", { hasText: title }).click();
}

test("day, model, events, sorting, refresh and reset", async ({ page }) => {
  test.setTimeout(90_000);
  await page.goto(url);
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
  await createSession(page, "Usage");
  // Two days ago: opus 100 + sonnet 10; today: opus 1000. New tokens = fresh + output.
  seed("Usage", [
    { agent: "claude", model: "opus", days_ago: 2, fresh: 90, cache_read: 500, output: 10 },
    { agent: "claude", model: "sonnet", days_ago: 2, fresh: 8, cache_read: 50, output: 2,
      plan_id: "plan-a", plan_node_id: "node-a", attempt_no: 2 },
    { agent: "claude", model: "opus", days_ago: 0, fresh: 900, cache_read: 5000, output: 100 },
  ]);
  await page.locator('.shell-tab[data-panel="tokens"]').click();
  await expect(tile(page, "Новые токены")).toHaveText("1,1 тыс");
  await expect(page.locator(".usage-coverage summary")).toContainText("Полнота данных");

  const plan = page.locator(".usage-plan");
  await plan.locator("summary").click();
  await expect(plan.getByRole("row", { name: /plan-a node-a 2 1 8 0 50 2 10/ })).toBeVisible();
  await expect(plan).toContainText("Без привязки к плану");
  await expect(page.locator(".usage-quota summary")).toHaveText("Квоты подписок");

  const groups = page.locator(".usage-group-by");
  await groups.getByRole("button", { name: "Агенты" }).click();
  await expect(page.locator('.usage-breakdown[data-kind="agent"]')).toBeVisible();
  await groups.getByRole("button", { name: "Модели" }).click();
  await expect(page.locator(".usage-breakdown")).toHaveCount(1);

  const panel = page.locator('.shell-panel[data-panel="tokens"]');
  await panel.evaluate((node) => { node.style.width = "320px"; });
  await expect(plan.locator("tr").last()).toHaveCSS("display", "grid");
  expect(await panel.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  await panel.evaluate((node) => { node.style.removeProperty("width"); });

  // The keyboard reaches the bars: two days ago is the third bar from the end.
  const bars = page.locator(".usage-chart").first().locator(".usage-hit");
  await expect(bars).toHaveCount(30);
  await bars.nth(27).focus();
  await page.keyboard.press("Enter");
  await expect(page.locator(".usage-chip")).toHaveCount(1);
  await expect(tile(page, "Новые токены")).toHaveText("110");
  await expect(page.locator(".usage-chart").nth(1).locator(".usage-picked")).toHaveCount(1);

  // A model narrows the selected day; the summary follows the slice.
  await page.locator('.usage-breakdown[data-kind="model"] .usage-part', { hasText: "opus" }).click();
  await expect(page.locator(".usage-chip")).toHaveCount(2);
  await expect(tile(page, "Новые токены")).toHaveText("100");
  await expect(tile(page, "Чтение кэша")).toHaveText("500");
  await expect(plan).not.toContainText("node-a");

  // The row of the table opens the events of the slice.
  await page.locator(".usage-table summary").click();
  await page.locator(".usage-row-open").first().click();
  await expect(page.locator(".usage-events tr")).toHaveCount(2);
  await expect(page.locator(".usage-events")).toContainText("Без привязки к плану");

  // Sorting from the header, with its state announced.
  const header = page.locator(".usage-table th", { hasText: "Новые токены" });
  await header.getByRole("button").click();
  await expect(header).toHaveAttribute("aria-sort", "descending");

  // A refresh brings new usage of the slice and keeps the slice, the sort and the open table.
  seed("Usage", [{ agent: "claude", model: "opus", days_ago: 2, fresh: 200, cache_read: 0, output: 0 }]);
  await page.getByRole("button", { name: "Обновить" }).click();
  await expect(tile(page, "Новые токены")).toHaveText("300");
  await expect(page.locator(".usage-chip")).toHaveCount(2);
  await expect(header).toHaveAttribute("aria-sort", "descending");
  await expect(page.locator(".usage-table")).toHaveAttribute("open", "");

  // «Экономия контекста» is off until a person turns it on, and the panel says so.
  const economy = page.locator(".usage-economy");
  await expect(economy.locator("summary")).toHaveText("Экономия контекста: выключена");
  await economy.locator("summary").click();
  await economy.getByRole("checkbox").check();
  await expect(economy.locator("summary")).toHaveText("Экономия контекста: включена");
  await expect(economy.getByRole("checkbox")).toBeChecked();

  await page.getByRole("button", { name: "Сбросить" }).click();
  await expect(page.locator(".usage-chip")).toHaveCount(0);
  await expect(tile(page, "Новые токены")).toHaveText("1,3 тыс");
});

test("appearance previews follow the mode and the chosen skin survives reload", async ({ page }) => {
  await page.goto(url);
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
  await createSession(page, "Palette");
  await page.getByRole("button", { name: "Настройки", exact: true }).click();
  const picker = page.getByRole("radiogroup", { name: "Скин" });
  const options = picker.getByRole("radio");
  await expect(options).toHaveCount(8);
  for (const mode of ["Светлая", "Тёмная"]) {
    await page.getByRole("radio", { name: mode, exact: true }).click();
    for (const option of await options.all()) {
      await option.click();
      await expect(option).toHaveAttribute("aria-checked", "true");
      const selected = await option.getAttribute("data-value");
      await expect(page.locator("html")).toHaveAttribute("data-theme", selected ?? "");
      const preview = await option.locator(".skin-preview").evaluate((node) => getComputedStyle(node).backgroundColor);
      await expect(page.locator(".shell-panels").first()).toHaveCSS("background-color", preview);
    }
  }
  await page.getByRole("radio", { name: "Как в системе" }).click();
  await page.emulateMedia({ colorScheme: "light" });
  await expect(page.locator("html")).toHaveAttribute("data-mode", "light");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.locator("html")).toHaveAttribute("data-mode", "dark");
  await page.getByRole("radio", { name: "Уменьшенное", exact: true }).click();
  await expect(page.locator(".settings-dialog")).toHaveCSS("backdrop-filter", /blur\(0px\)|none/);

  await page.setViewportSize({ width: 320, height: 760 });
  const body = page.locator(".settings-body");
  expect(await body.evaluate((node) => node.scrollWidth - node.clientWidth)).toBeLessThanOrEqual(1);
  await options.last().press("Home");
  await options.first().press("ArrowRight");
  await expect(options.nth(1)).toHaveAttribute("aria-checked", "true");
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "glass");
});
