/** A web model works on a concept through the real companion; a person applies its change. */
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium, expect, test, type Page } from "@playwright/test";
import { startDaemon } from "./web_daemon";

/** Like Gemini, with a model that calls an AConsole tool and then sums up. */
const MODEL = `<!doctype html><main><rich-textarea>
  <div class="ql-editor" contenteditable="true" role="textbox" style="min-height:40px;white-space:pre-wrap"></div>
</rich-textarea><button class="send-button">Send</button><div id="log"></div></main><script>
  const field = document.querySelector(".ql-editor");
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    field.textContent = event.clipboardData.getData("text/plain");
  });
  let sent = 0;
  document.querySelector(".send-button").addEventListener("click", () => {
    const asked = field.textContent;
    field.textContent = "";
    const query = document.createElement("user-query");
    query.style.display = "block";
    query.style.whiteSpace = "pre-wrap";
    query.textContent = asked;
    log.append(query);
    sent += 1;
    history.pushState({}, "", "/app/dialog" + sent);
    const answer = document.createElement("message-content");
    answer.style.display = "block";
    answer.innerHTML = asked.includes("Составь план") && asked.includes("работа над концепцией")
      ? '<p>План готов.</p><pre><code class="language-aconsole">{"tool": "plan_draft", "title": "Кэш", "nodes": [{"key": "a", "title": "Слой кэша", "paths": ["app.py"]}]}</code></pre>'
      : asked.includes("работа над концепцией")
      ? '<p>Добавлю раздел.</p><pre><code class="language-aconsole">{"tool": "concept_section", "heading": "Риски", "markdown": "Устаревание кэша."}</code></pre>'
      : asked.includes("Результаты инструментов") ? "<p>Готово: раздел добавлен.</p>" : "<p>?</p>";
    log.append(answer);
  });
</script>`;

function imitate(folder: string): Server {
  const [key, cert] = [join(folder, "key.pem"), join(folder, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
    "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  return createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (_request, response) => {
    response.setHeader("content-type", "text/html; charset=utf-8");
    response.end(MODEL);
  });
}

async function session(page: Page, create: boolean): Promise<void> {
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
  if (create) {
    await page.getByRole("button", { name: /Новая сессия/ }).first().click();
    await page.getByRole("textbox", { name: /Название сессии/ }).fill("Concept work");
    await page.getByRole("button", { name: /Создать сессию/ }).click();
  }
  await page.locator(".client-session-button", { hasText: "Concept work" }).click();
}

test("a web model reads the concept, a person applies its change, the model hears back", async () => {
  test.setTimeout(180_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-concept-"));
  const sites = imitate(folder);
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  const plain = await chromium.launch();
  let context;
  try {
    // The Web panel prepares the folder of the companion.
    const first = await plain.newPage();
    await first.goto(daemon.url);
    await session(first, true);
    await first.locator('.shell-tab[data-panel="web"]').click();
    await first.getByText("Расширение для вставки и возврата ответа: не подключено").click();
    const companion = await first.getByLabel("Папка расширения").inputValue();
    await plain.close();

    context = await chromium.launchPersistentContext(join(folder, "profile"), {
      channel: "chromium",
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
    const page = await context.newPage();
    await page.goto(daemon.url);
    await session(page, false);
    await page.locator('.shell-tab[data-panel="concepts"]').click();
    const panel = page.locator(".concept-work");

    await panel.getByRole("button", { name: "+ Новая концепция" }).click();
    await panel.getByLabel("Название").fill("Кэш ответов");
    await panel.getByLabel("Текст концепции").fill("## Цель\n\nОтвечать быстрее.");
    await panel.getByRole("button", { name: "Сохранить" }).click();
    await expect(panel.locator(".concept-doc")).toContainText("Отвечать быстрее.");

    await panel.getByLabel("Сайт", { exact: true }).selectOption("gemini");
    const opened = context.waitForEvent("page");
    await panel.getByLabel("Задача для модели").fill("Добавь риски");
    await panel.getByLabel("Задача для модели").press("Enter");
    const site = await opened;
    const call = panel.locator(".concept-call");
    await expect(call).toContainText("Раздел концепции · ждёт решения", { timeout: 40_000 });
    await expect(call).toContainText("Раздел «Риски»: что изменится");
    await expect(call.locator("pre")).toContainText("+ Устаревание кэша.");

    await call.getByRole("button", { name: "Применить" }).click();
    await expect(panel.locator(".concept-doc")).toContainText("Устаревание кэша.");
    await expect(panel.getByLabel("Ревизия")).toHaveValue("2");
    await expect(panel.locator(".web-message").last()).toContainText("Готово: раздел добавлен.",
      { timeout: 40_000 });
    await expect(panel.locator(".web-message details")).toHaveCount(1);
    expect(context.pages().filter((item) => item.url().startsWith("https://"))).toEqual([site]);

    // "New dialog" stays chosen when the panel reads its state again.
    const dialogs = panel.getByLabel("Диалог с моделью");
    await dialogs.selectOption("");
    await page.locator('.shell-tab[data-panel="web"]').click();
    await page.locator('.shell-tab[data-panel="concepts"]').click();
    await expect(dialogs).toHaveValue("");
    await expect(panel.getByLabel("Сайт", { exact: true })).toBeVisible();

    // A save over a revision saved meanwhile keeps the text typed and shows the newer one.
    await panel.getByRole("button", { name: "Редактировать" }).click();
    await panel.getByLabel("Текст концепции").fill("## Цель\n\nМоя правка.");
    const other = await context.newPage();
    await other.goto(daemon.url);
    await session(other, false);
    await other.locator('.shell-tab[data-panel="concepts"]').click();
    const second = other.locator(".concept-work");
    await second.getByRole("button", { name: "Редактировать" }).click();
    await second.getByLabel("Текст концепции").fill("## Цель\n\nЧужая правка.");
    await second.getByRole("button", { name: "Сохранить" }).click();
    await expect(second.locator(".concept-doc")).toContainText("Чужая правка.");
    await other.close();
    await panel.getByRole("button", { name: "Сохранить", exact: true }).click();
    await expect(panel.locator(".concept-conflict")).toContainText("сохранена ревизия 3");
    await expect(panel.getByLabel("Текст концепции")).toHaveValue("## Цель\n\nМоя правка.");
    await panel.getByRole("button", { name: "Сохранить мой текст поверх ревизии 3" }).click();
    await expect(panel.locator(".concept-doc")).toContainText("Моя правка.");
    await expect(panel.getByLabel("Ревизия")).toHaveValue("4");

    // An older revision comes back as a new one.
    await panel.getByLabel("Ревизия").selectOption("2");
    await expect(panel.locator(".concept-doc")).toContainText("Устаревание кэша.");
    await panel.getByRole("button", { name: "Восстановить ревизию 2" }).click();
    await expect(panel.getByLabel("Ревизия")).toHaveValue("5");
    await expect(panel.locator(".concept-doc")).toContainText("Устаревание кэша.");
    if (process.env["ACONSOLE_SHOTS"]) await page.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/concept.png` });
  } finally {
    await context?.close();
    await plain.close();
    sites.closeAllConnections();
    sites.close();
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});

test("a plan draft of a concept opens the plan of its own project when two are side by side", async () => {
  test.setTimeout(180_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-concept-plan-"));
  const second = join(folder, "second");
  mkdirSync(second);
  writeFileSync(join(second, "app.py"), "y = 2\n");
  const sites = imitate(folder);
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  const plain = await chromium.launch();
  let context;
  try {
    const first = await plain.newPage();
    await first.goto(daemon.url);
    await session(first, true);
    await first.locator('.shell-tab[data-panel="web"]').click();
    await first.getByText("Расширение для вставки и возврата ответа: не подключено").click();
    const companion = await first.getByLabel("Папка расширения").inputValue();
    await plain.close();

    context = await chromium.launchPersistentContext(join(folder, "profile"), {
      channel: "chromium", viewport: { width: 1500, height: 850 },
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
    const page = await context.newPage();
    await page.goto(daemon.url);
    await session(page, false);
    await page.locator(".project-open:visible").first().click();
    const menu = page.locator(".project-menu:visible");
    await menu.getByRole("textbox", { name: "Папка проекта" }).fill(second);
    await menu.getByRole("button", { name: "Открыть", exact: true }).click();
    const left = page.getByRole("region", { name: "Проект project" });
    const right = page.getByRole("region", { name: "Проект second" });
    await expect(right).toBeVisible();
    await right.getByRole("button", { name: "Новая сессия" }).first().click();
    await right.getByRole("textbox", { name: /Название сессии/ }).fill("Other work");
    await right.getByRole("button", { name: /Создать сессию/ }).click();
    await right.locator('.shell-tab[data-panel="index"]').click();
    await page.locator(".project-pane:visible .project-other")
      .getByRole("button", { name: /Перейти/ }).click();
    await expect(left).toBeVisible();
    await page.locator(".project-side:visible").click();
    for (const pane of [left, right]) await expect(pane).toBeVisible();
    const rightTab = await right.locator('.shell-tab[aria-pressed="true"]').getAttribute("data-panel");

    await left.locator('.shell-tab[data-panel="concepts"]').click();
    const panel = left.locator(".concept-work");
    await panel.getByRole("button", { name: "+ Новая концепция" }).click();
    await panel.getByLabel("Название").fill("Кэш ответов");
    await panel.getByLabel("Текст концепции").fill("## Цель\n\nОтвечать быстрее.");
    await panel.getByRole("button", { name: "Сохранить" }).click();
    await panel.getByLabel("Сайт", { exact: true }).selectOption("gemini");
    await panel.getByLabel("Задача для модели").fill("Составь план");
    await panel.getByLabel("Задача для модели").press("Enter");
    const call = panel.locator(".concept-call");
    await expect(call).toContainText("ждёт решения", { timeout: 40_000 });
    await call.getByRole("button", { name: "Применить" }).click();
    await call.getByRole("button", { name: "Открыть черновик" }).click();

    await expect(left.locator('.shell-tab[data-panel="plan"]')).toHaveAttribute("aria-pressed", "true");
    await expect(right.locator(`.shell-tab[data-panel="${rightTab}"]`)).toHaveAttribute("aria-pressed", "true");
    await expect(right.locator('.shell-tab[data-panel="plan"]')).not.toHaveAttribute("aria-pressed", "true");
  } finally {
    await context?.close();
    await plain.close();
    sites.closeAllConnections();
    sites.close();
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});
