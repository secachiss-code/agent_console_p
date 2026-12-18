import { spawn } from "node:child_process";
import { join, resolve } from "node:path";
import { expect, test } from "@playwright/test";

const APP = resolve(import.meta.dirname, "../../../../..");
const client = process.env["ACONSOLE_E2E_CLIENT"];
const extractedWheel = process.env["ACONSOLE_E2E_SITE"];

test("starter tools from the release wheel install without a catalog server", async ({ page }) => {
  test.skip(!client || !extractedWheel, "Runs against a built release candidate");
  test.setTimeout(120_000);
  const daemon = spawn(resolve(APP, "../.venv/bin/python"),
    [join(APP, "tests/e2e/project_state_daemon.py"), client ?? "", "--bundled"], {
      stdio: ["ignore", "pipe", "inherit"],
      env: { ...process.env, PYTHONPATH: extractedWheel, PYTHON_GIL: "0", LD_LIBRARY_PATH: "" },
    });
  try {
    const url = await new Promise<string>((ready, fail) => {
      let output = "";
      daemon.stdout.on("data", (chunk: Buffer) => {
        output += chunk.toString();
        const address = /listening at (http:\S+)/.exec(output)?.[1];
        if (address) ready(address);
      });
      daemon.once("error", fail);
      daemon.once("exit", (code) => { fail(new Error(`Daemon exited with ${code}: ${output}`)); });
    });
    await page.goto(url);
    await expect(page.getByText("Готово", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: /Новая сессия/ }).first().click();
    await page.getByRole("textbox", { name: /Название сессии/ }).fill("Analyzer reports");
    await page.getByRole("button", { name: /Создать сессию/ }).click();
    await page.locator(".client-session-button", { hasText: "Analyzer reports" }).click();
    await page.getByRole("button", { name: "Настройки", exact: true }).click();
    await page.getByRole("button", { name: "Расширения" }).click();
    await expect(page.getByText(/доступны для установки без сети/)).toBeVisible();
    const cards = page.locator(".extension-card");
    await expect(cards).toHaveCount(5);
    for (const id of ["ruff", "pyright", "vulture", "pre-commit", "python-profiler"]) {
      const item = page.locator(`.extension-card[data-extension="${id}"]`);
      await item.getByRole("button", { name: /Установить/ }).click();
      await expect(item.getByRole("button", { name: /Удалить/ })).toBeVisible({ timeout: 30_000 });
    }
    await page.getByRole("button", { name: "Установленные" }).click();
    await expect(cards).toHaveCount(5);
    for (const title of ["Линтинг", "Проверка типов", "Неиспользуемый код", "Хуки pre-commit"]) {
      await page.getByRole("group", { name: title, exact: true })
        .getByRole("checkbox").check();
    }
    const profile = page.getByRole("group", { name: "Профилирование сценария", exact: true });
    await profile.getByRole("textbox", { name: /Файл сценария/ }).fill("bench.py");
    await profile.getByRole("checkbox").check();
    await page.getByRole("button", { name: "Закрыть настройки" }).click();
    await page.locator('.shell-tab[data-panel="index"]').click();
    await page.locator('[data-tab="diagnostics"]').click();
    const output = page.locator(".diag-list");
    const search = page.getByRole("searchbox", { name: "Поиск замечаний" });
    for (const code of ["F401", "reportAssignmentType", "V104"]) {
      await search.fill(code);
      await expect(output).toContainText(code, { timeout: 30_000 });
    }
    await search.fill("pre-commit:no-fixme");
    await expect(output).not.toContainText("pre-commit:no-fixme");
    await page.getByRole("radio", { name: "Анализаторы" }).click();
    await page.getByRole("button", { name: "Запустить: Хуки pre-commit", exact: true }).click();
    await page.getByRole("radio", { name: "Проблемы" }).click();
    await expect(output).toContainText("pre-commit:no-fixme", { timeout: 30_000 });
    await page.getByRole("radio", { name: "Анализаторы" }).click();
    await page.getByRole("button", { name: "Запустить: Профилирование сценария", exact: true }).click();
    await expect(page.locator(".diag-runs")).toContainText(/bench\.py:.*функций/, { timeout: 30_000 });
  } finally {
    if (daemon.exitCode === null && daemon.signalCode === null) {
      const ended = new Promise((done) => daemon.once("exit", done));
      daemon.kill("SIGTERM");
      await ended;
    }
  }
});
