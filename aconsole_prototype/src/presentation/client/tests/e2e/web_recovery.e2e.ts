/**
 * D4: the browser stops in the middle of a delivery and starts again with the same profile.
 *
 * Before the right to click, the claim runs out and the question is delivered
 * by the new browser, with one click in all. After the right to click, and
 * with no sign from the site, nothing is sent again: the question waits for a
 * person to say what happened. The imitated sites count the real clicks.
 */
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium, expect, test, type BrowserContext, type Page } from "@playwright/test";
import { startDaemon } from "./web_daemon";

const clicks = { perplexity: 0, kimi: 0 };
let perplexityLoads = 0;

/** The field comes only on a second load: the first browser never gets past it. */
function perplexity(load: number): string {
  return `<!doctype html><main id="page"></main><script>
  const field = document.createElement("textarea"); field.id = "ask-input";
  const button = document.createElement("button"); button.dataset.testid = "submit-button";
  const log = document.createElement("div");
  setTimeout(() => page.append(field, button, log), ${load === 1 ? 600_000 : 0});
  button.addEventListener("click", () => {
    fetch("/click?site=perplexity", { method: "POST" });
    const query = document.createElement("div");
    query.className = "group/query";
    query.textContent = field.value;
    field.value = "";
    const answer = document.createElement("div");
    answer.id = "markdown-content-1";
    answer.textContent = "Доставлено после перезапуска.";
    log.append(query, answer);
  });
</script>`;
}

/** The click is taken and nothing shows: whether the question went is unknown. */
const KIMI = `<!doctype html><div class="chat-input-editor" contenteditable="true" role="textbox"
  style="min-height:40px;white-space:pre-wrap"></div><div class="send-button-container">Send</div><script>
  const field = document.querySelector(".chat-input-editor");
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    field.textContent = event.clipboardData.getData("text/plain");
  });
  document.querySelector(".send-button-container").addEventListener("click", () => {
    fetch("/click?site=kimi", { method: "POST" });
  });
</script>`;

async function openPanel(page: Page): Promise<void> {
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
  await page.locator(".client-session-button", { hasText: "Web work" }).click();
  const panel = page.locator(".web-panel");
  if (!await panel.isVisible()) await page.locator('.shell-tab[data-panel="web"]').click();
  await expect(panel.getByLabel("Вопрос", { exact: true })).toBeVisible();
}

test("a stopped browser: before the click the question goes again, after it a person decides", async () => {
  test.setTimeout(300_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-recovery-"));
  const [key, cert] = [join(folder, "key.pem"), join(folder, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
    "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  const sites = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
    const host = request.headers.host ?? "";
    if (request.method === "POST" && request.url?.startsWith("/click")) {
      if (host.includes("kimi")) clicks.kimi += 1;
      else clicks.perplexity += 1;
      response.end("");
      return;
    }
    response.setHeader("content-type", "text/html; charset=utf-8");
    if (host === "www.perplexity.ai") response.end(perplexity(perplexityLoads += 1));
    else if (host === "www.kimi.com") response.end(KIMI);
    else response.end("<!doctype html><p>nothing</p>");
  });
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  const plain = await chromium.launch();
  let context: BrowserContext | undefined;
  const launch = async (companion: string): Promise<BrowserContext> => chromium.launchPersistentContext(
    join(folder, "profile"), {
      channel: "chromium",
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
  try {
    const first = await plain.newPage();
    await first.goto(daemon.url);
    await expect(first.getByText("Готово", { exact: true })).toBeVisible();
    await first.getByRole("button", { name: /Новая сессия/ }).first().click();
    await first.getByRole("textbox", { name: /Название сессии/ }).fill("Web work");
    await first.getByRole("button", { name: /Создать сессию/ }).click();
    await openPanel(first);
    await first.getByText("Расширение для вставки и возврата ответа: не подключено").click();
    const companion = await first.getByLabel("Папка расширения").inputValue();
    await plain.close();

    const ask = async (page: Page, site: string, text: string): Promise<Page> => {
      const panel = page.locator(".web-panel");
      await panel.getByRole("button", { name: "+ Новый диалог" }).click();
      await panel.getByLabel("Сайт", { exact: true }).selectOption(site);
      await panel.getByLabel("Отправлять и забирать ответ автоматически").check();
      const opened = page.context().waitForEvent("page");
      await panel.getByLabel("Вопрос", { exact: true }).fill(text);
      await panel.getByLabel("Вопрос", { exact: true }).press("Enter");
      return opened;
    };

    // Before the right to click: the browser stops while the site is not ready.
    context = await launch(companion);
    let page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    await expect(page.locator(".web-panel").getByText("Расширение подключено", { exact: true })).toBeVisible();
    const waiting = await ask(page, "perplexity", "Дойдёт ли?");
    await expect(waiting.getByRole("status")).toBeVisible({ timeout: 20_000 });
    await context.close();
    expect(clicks.perplexity).toBe(0);

    context = await launch(companion);
    page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    const panel = page.locator(".web-panel");
    await panel.locator(".web-list li", { hasText: "Дойдёт ли?" }).locator("button").first().click();
    // The claim of the stopped browser runs out (30 s); the new one takes the question.
    await expect(panel.locator(".web-message-text")).toHaveText(["Дойдёт ли?", /Доставлено после перезапуска/],
      { timeout: 90_000 });
    expect(clicks.perplexity).toBe(1);

    // After the right to click: the site never shows the question, the browser stops.
    const lost = await ask(page, "kimi", "Ушёл ли?");
    await expect(panel.locator(".web-fixes").getByRole("button", { name: "Открыть беседу" }))
      .toBeVisible({ timeout: 20_000 });
    await expect.poll(() => clicks.kimi, { timeout: 10_000 }).toBe(1);
    void lost;
    await context.close();

    context = await launch(companion);
    page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    const again = page.locator(".web-panel");
    await again.locator(".web-list li", { hasText: "Ушёл ли?" }).locator("button").first().click();
    // No confirmation within two minutes: a person reconciles; nothing is clicked again.
    await expect(again.locator(".web-live")).toContainText("неизвестно, ушёл ли вопрос", { timeout: 180_000 });
    await expect(again.locator(".web-fixes").getByRole("button", { name: "Вопрос не ушёл" })).toBeVisible();
    expect(clicks.kimi).toBe(1);
    expect(context.pages().filter((item) => item.url().includes("kimi"))).toHaveLength(0);
  } finally {
    await context?.close();
    await plain.close();
    sites.closeAllConnections();
    sites.close();
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});
