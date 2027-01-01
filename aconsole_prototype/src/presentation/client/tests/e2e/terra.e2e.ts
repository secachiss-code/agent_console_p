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

test("Terra pair and terminal survive twenty material changes", async ({ page }) => {
  test.setTimeout(120_000);
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.setViewportSize({ width: 1500, height: 850 });
  await page.goto(url);
  await startAgent(page, pane(page, "project"), "Alpha");

  const term = page.locator(".xterm:visible").first();
  await term.evaluate((node) => { node.dataset.instance = "alpha"; });
  const draft = page.getByRole("textbox", { name: "Сообщение агенту" });
  if (await draft.isVisible()) await draft.fill("Черновик · 41");
  const line = term.locator(".xterm-rows > div").filter({hasText:"agent ready"}).first();
  const rect = (await line.boundingBox())!;
  await page.mouse.move(rect.x + 2, rect.y + 4);
  await page.mouse.down();
  await page.mouse.move(rect.x + 94, rect.y + 4, { steps: 7 });
  await page.mouse.up();
  const selection = term.locator(".xterm-selection div");
  await expect(selection.first()).toBeVisible();
  const other = await page.context().newPage();
  await other.goto(url);
  await expect(other.locator(".project-open:visible").first()).toBeVisible();
  const gear = page.getByRole("button", { name: "Настройки", exact: true });
  await gear.click();
  const dialog = page.locator(".settings-dialog[open]");
  const material = dialog.locator("[data-pref=glass] button");
  await expect(material).toHaveCount(2);
  const frames: string[] = [];
  const sockets: string[] = [];
  page.on("websocket", (socket) => sockets.push(socket.url()));
  const connection = await page.context().newCDPSession(page);
  await connection.send("Network.enable");
  connection.on("Network.webSocketFrameSent", ({ response }) => frames.push(response.payloadData));
  for (let index = 0; index < 20; index++) {
    const glass = index % 2 ? "full" : "reduced";
    await other.evaluate((glass) => {
      const key = "aconsole.ui";
      localStorage.setItem(key, JSON.stringify({ ...JSON.parse(localStorage.getItem(key)!), theme: "ads", glass }));
    }, glass);
    await expect(dialog.locator("[data-pref=glass] [aria-checked=true]")).toHaveAttribute("data-value", glass);
  }
  await expect(dialog.locator("[data-action=restore-appearance]")).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(gear).toBeFocused();
  expect(sockets).toEqual([]);
  expect(frames.filter((frame) => /session.start|pty.start|approval.answer|agent.send|analysis.groups/.test(frame))).toEqual([]);
  await expect(term).toHaveAttribute("data-instance", "alpha");
  await expect(selection.first()).toBeVisible();
  if (await draft.isVisible()) await expect(draft).toHaveValue("Черновик · 41");
  await other.close();
  await openFolder(page, join(base, "second"));
  await expect(pane(page, "second")).toBeVisible();
  await startAgent(page, pane(page, "second"), "Beta");
  await expect(pane(page, "project")).toBeHidden();

  await pane(page, "second").locator(".project-side").click();
  await expect(pane(page, "project")).toBeVisible();
  for (const width of [1440, 1123, 1122, 1123, 761, 760, 561, 560, 390, 320]) {
    await page.setViewportSize({ width, height: 850 });
    await expect(page.locator(".project-pane:visible")).toHaveCount(width >= 1123 ? 2 : 1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    if ([1123, 390].includes(width)) await page.screenshot({path: `test-results/terra-pane-${width}.png`});
  }
  expect(errors).toEqual([]);
});
