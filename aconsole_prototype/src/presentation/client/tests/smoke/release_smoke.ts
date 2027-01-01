/**
 * The browser journey of the release smoke (tests/release/test_release_smoke.py).
 * Node runs this file directly: its types are stripped, so it uses only erasable syntax.
 * The result is one JSON object on stdout.
 */
import { chromium, type Browser, type Page } from "@playwright/test";

declare const process: {
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly stdout: { write(text: string): void };
  readonly stderr: { write(text: string): void };
  exit(code: number): never;
};

function env(name: string): string {
  const value = process.env[name];
  if (value === undefined || value === "") throw new Error(`${name} is not set`);
  return value;
}

async function main(): Promise<void> {
  const browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
  try {
    await journey(browser, page);
  } catch (error) {
    const screenshots = process.env["SMOKE_SCREENSHOTS"] ?? "";
    if (screenshots) await page.screenshot({ path: screenshots + "/failure.png" });
    const text = await page.locator("body").innerText();
    throw new Error(`${String(error)}\n--- page text ---\n${text.slice(0, 4000)}`);
  }
}

async function journey(browser: Browser, page: Page): Promise<void> {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto(env("SMOKE_URL"));
  await page.waitForSelector('[data-role="connection"][data-state="ready"]', { timeout: 10000 });
  const screenshots = process.env["SMOKE_SCREENSHOTS"] ?? "";
  const folder = page.getByRole("textbox", { name: "Папка проекта" });
  await folder.fill("not-an-absolute-path");
  await page.getByRole("button", { name: "Открыть проект", exact: true }).click();
  await page.getByRole("alert").filter({ hasText: "existing absolute path" }).waitFor();
  await folder.fill(env("SMOKE_PROJECT"));
  if (screenshots) {
    await page.screenshot({ path: screenshots + "/setup-project.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.screenshot({ path: screenshots + "/setup-project-narrow.png" });
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await page.getByRole("button", { name: "Открыть проект", exact: true }).click();
  // Codex, Claude and OpenCode open a dialog; Gemini CLI still runs in a plain terminal.
  const installed = page.getByRole("button", { name: "Gemini CLI", exact: true });
  await page.getByRole("button", { name: "Codex", exact: true }).waitFor();
  await page.waitForSelector('[data-role="connection"][data-state="ready"]');
  if (screenshots) await page.screenshot({ path: screenshots + "/setup-profile.png" });
  // Choosing the profile reloads the page; the old one must not answer the next steps.
  await Promise.all([page.waitForEvent("load"), installed.click()]);
  await page.getByRole("button", { name: "Новая сессия", exact: true }).first().waitFor();
  await page.waitForSelector('[data-role="connection"][data-state="ready"]');
  const project = await page.evaluate(async () => {
    const response = await fetch("/bootstrap");
    return ((await response.json()) as { projectId: string }).projectId;
  });
  const rejectSocket = (projectId: string): Promise<boolean> => new Promise((resolve) => {
    const url = location.origin.replace(/^http/, "ws") + "/ws?project_id=" +
      encodeURIComponent(projectId);
    const socket = new WebSocket(url);
    socket.onopen = () => { socket.close(); resolve(false); };
    socket.onclose = () => resolve(true);
  });
  const unauthenticated = await browser.newPage();
  await unauthenticated.goto(env("SMOKE_URL") + "build.json");
  if (!(await unauthenticated.evaluate(rejectSocket, project))) {
    throw new Error("anonymous connection to the selected project was not refused");
  }
  await unauthenticated.close();
  if (!(await page.evaluate(rejectSocket, project + "-foreign"))) {
    throw new Error("authenticated connection to a different project was not refused");
  }
  const connectionText = await page.locator('[data-role="connection"]').textContent();
  const connection = (connectionText ?? "").replace("Связь: ", "");
  await page.locator(".project-add").click();
  await page.getByLabel("Название сессии").fill("Smoke session");
  if (screenshots) await page.screenshot({ path: screenshots + "/new-session.png" });
  await page.getByRole("button", { name: "Создать сессию", exact: true }).click();
  await page.getByRole("button", { name: "Smoke session", exact: true }).waitFor();
  await page.reload();
  await page.getByRole("button", { name: "Smoke session", exact: true }).waitFor();
  const sessions = await page.locator('[data-role="session-list"] [data-role="session"]').count();
  await page.getByRole("button", { name: "Smoke session", exact: true }).click();
  await page.waitForSelector('[data-view="shell"]');
  const initialTerminalHidden = await page
    .locator('section[data-panel="terminal"]')
    .evaluate((node) => (node as HTMLElement).hidden);
  if (initialTerminalHidden) {
    throw new Error("terminal panel stayed hidden after opening the workspace");
  }
  // 0.2.29: the agent of a session is a glass switch; checked means the server confirmed a running PTY.
  const start = page.getByRole("switch", { name: "Агент сессии", exact: true, checked: false });
  const stop = page.getByRole("switch", { name: "Агент сессии", exact: true, checked: true });
  const limits = page.getByRole("region", { name: "Лимиты CLI" });
  await limits.getByText("Нет запущенных агентов CLI").waitFor();
  const output = (text: string) => page.locator(".xterm-rows").getByText(text, { exact: false });
  await start.click();
  await output("PTY ready in").waitFor();
  await output("browser-project").waitFor();
  await page.locator(".xterm-helper-textarea").focus();
  await page.keyboard.type("hello agent");
  await page.keyboard.press("Enter");
  await output("PTY reply: hello agent").waitFor();
  const sidebar = page.getByRole("complementary", { name: "Сессии" });
  const card = await sidebar.boundingBox();
  const footer = await limits.boundingBox();
  if (!card || !footer || Math.abs(card.y + card.height - footer.y - footer.height) > 2) {
    throw new Error("CLI limits are not anchored to the bottom of the sidebar");
  }
  if (screenshots) {
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: screenshots + "/terminal-running.png" });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: screenshots + "/terminal-running-light.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.screenshot({ path: screenshots + "/terminal-running-narrow.png" });
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await page.reload();
  await page.getByRole("button", { name: "Smoke session", exact: true }).click();
  await output("PTY reply: hello agent").waitFor();
  await stop.click();
  await page.getByRole("status").filter({ hasText: "Agent exited" }).waitFor();
  await limits.getByText("Нет запущенных агентов CLI").waitFor();
  const panels: string[] = [];
  for (const id of ["terminal", "plan", "diff", "concepts", "tokens", "index", "web"]) {
    const button = page.locator(`button.shell-tab[data-panel="${id}"]`);
    await button.click();
    if (await button.getAttribute("aria-pressed") !== "true") {
      throw new Error(`panel ${id} did not become active`);
    }
    const host = page.locator(`section[data-panel="${id}"]`);
    if (await host.evaluate((node) => (node as HTMLElement).hidden)) {
      throw new Error(`panel ${id} stayed hidden`);
    }
    if (id === "plan") {
      await host.getByText("Review browser workspace", {exact:true}).click();
      await host.locator('.plan-node[data-focus="true"]').waitFor();
    } else if (id === "diff") {
      await host.getByText("workspace needle", {exact:false}).waitFor();
    } else if (id === "concepts") {
      await host.getByText("Persisted browser concept body", {exact:true}).waitFor();
    } else if (id === "tokens") {
      await host.getByLabel("Охват").selectOption("project");
      await host.getByText("Новые токены").first().waitFor();
    } else if (id === "index") {
      await host.getByRole("searchbox", {name: "Найти файл, функцию или текст"}).fill("workspace needle");
      await host.getByRole("button", {name: "Найти", exact:true}).click();
      const match = host.locator('.index-hit[data-path="tracked.txt"]');
      await match.getByText("workspace needle").waitFor();
    }
    if (screenshots && id !== "terminal") {
      await page.screenshot({path: screenshots + "/panel-" + id + ".png"});
    }
    panels.push(id);
    if (id !== "terminal") {
      await button.click();
      if (await page.locator('[data-view="shell"]').getAttribute("data-panel") !== "terminal") {
        throw new Error(`panel ${id} did not return to terminal`);
      }
    }
  }
  const build = await page.request.get(env("SMOKE_URL") + "build.json");
  const buildId = ((await build.json()) as { build_id: string }).build_id;
  if (screenshots) {
    await page.screenshot({ path: screenshots + "/workspace-light.png" });
    await page.emulateMedia({ colorScheme: "dark" });
    await page.screenshot({ path: screenshots + "/workspace-dark.png" });
    await page.setViewportSize({ width: 700, height: 800 });
    await page.emulateMedia({ colorScheme: "light" });
    await page.screenshot({ path: screenshots + "/workspace-narrow.png" });
  }
  await browser.close();
  process.stdout.write(JSON.stringify({ connection, sessions, panels, errors, build_id: buildId }));
}

main().catch((error: unknown) => {
  process.stderr.write(error instanceof Error ? error.stack ?? error.message : String(error));
  process.exit(1);
});
