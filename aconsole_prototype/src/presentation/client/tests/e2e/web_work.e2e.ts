/** One Web session over two imitated sites: a photo by request, a file of a person, the missed part. */
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium, expect, test } from "@playwright/test";
import { startDaemon } from "./web_daemon";

/** What a site got: the name, the size and the sum of the bytes of each file. */
const TAKE = `const got = [];
  async function take(files) {
    for (const file of files) {
      const bytes = new Uint8Array(await file.arrayBuffer());
      got.push(file.name + ":" + bytes.length + ":" + bytes.reduce((sum, item) => (sum + item) % 65521, 0));
      const chip = document.createElement("span"); chip.textContent = file.name; chips.append(chip);
    }
  }
  function answer(tag, className, html) {
    const node = document.createElement(tag); node.className = className; node.style.display = "block";
    node.innerHTML = html; log.append(node);
  }`;

/** Takes files only from a paste; its first answer asks AConsole for the photo. */
const GEMINI = `<!doctype html><main><div id="chips"></div><rich-textarea>
  <div class="ql-editor" contenteditable="true" role="textbox" style="min-height:40px;white-space:pre-wrap"></div>
</rich-textarea><button class="send-button">Send</button><div id="log"></div></main><script>${TAKE}
  const field = document.querySelector(".ql-editor");
  let sent = 0;
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    if (event.clipboardData.files.length > 0) { take([...event.clipboardData.files]); return; }
    field.textContent = event.clipboardData.getData("text/plain");
  });
  document.querySelector(".send-button").addEventListener("click", () => {
    sent += 1;
    const query = document.createElement("user-query"); query.style.cssText = "display:block;white-space:pre-wrap";
    query.textContent = chips.textContent + "\\n" + field.textContent; log.append(query);
    field.replaceChildren(); chips.replaceChildren();
    history.pushState({}, "", "/app/dialog");
    answer("message-content", "", sent === 1
      ? '<p>Смотрю фото.</p><pre><code>{"tool": "file_read", "path": "photo.png"}</code></pre>'
      : "<p>Получено " + (got.splice(0).join(", ") || "без файлов") + "</p>");
  });
</script>`;

/** Takes files only through its file field. */
const CHATGPT = `<!doctype html><main><div id="chips"></div><input type="file" multiple style="display:none">
<div id="prompt-textarea" contenteditable="true" role="textbox" style="min-height:40px;white-space:pre-wrap"></div>
<button data-testid="send-button">Send</button><button id="get">Скачать</button><div id="log"></div></main><script>${TAKE}
  const field = document.querySelector("#prompt-textarea");
  document.querySelector("input").addEventListener("change", (event) => { take([...event.target.files]); });
  document.querySelector("#get").addEventListener("click", () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([new Uint8Array([0, 255, 137, 7])], { type: "application/pdf" }));
    link.download = "отчёт.pdf"; link.click();
  });
  document.querySelector("button").addEventListener("click", () => {
    const query = document.createElement("div"); query.dataset.messageAuthorRole = "user"; query.style.whiteSpace = "pre-wrap";
    query.textContent = field.innerText; log.append(query); field.replaceChildren(); chips.replaceChildren();
    history.pushState({}, "", "/c/1");
    const box = document.createElement("div"); box.dataset.messageAuthorRole = "assistant";
    box.innerHTML = '<div class="markdown"><p>Второй сайт: ' + got.splice(0).join(", ") + "</p></div>"; log.append(box);
  });
</script>`;

function imitate(folder: string): Server {
  const [key, cert] = [join(folder, "key.pem"), join(folder, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
    "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  return createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
    response.setHeader("content-type", "text/html; charset=utf-8");
    response.end(request.headers.host === "gemini.google.com" ? GEMINI : CHATGPT);
  });
}

const sum = (bytes: Uint8Array): number => bytes.reduce((all, item) => (all + item) % 65521, 0);

test("a model gets the photo it asks for, and each site gets what it has not seen", async () => {
  test.setTimeout(150_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-web-work-"));
  const sites = imitate(folder);
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  let context;
  try {
    // The first visit of the panel writes the folder of the companion.
    const plain = await chromium.launch();
    const first = await plain.newPage();
    await first.goto(daemon.url);
    await expect(first.getByText("Готово", { exact: true })).toBeVisible();
    await first.getByRole("button", { name: /Новая сессия/ }).first().click();
    await first.locator(".session-dialog").getByLabel("Агент", { exact: true })
      .selectOption({ label: "Web — сайты в вашем браузере" });
    await first.locator(".session-dialog").getByRole("button", { name: "Создать сессию" }).click();
    await expect(first.locator(".web-panel")).toBeVisible();
    const companion = join(folder, "data/aconsole/companion");
    await expect(first.getByText("не подключено")).toBeVisible();
    await plain.close();

    context = await chromium.launchPersistentContext(join(folder, "profile"), {
      channel: "chromium", viewport: { width: 1280, height: 1000 },
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        // No name resolves to the network: the real sites must never see this test.
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
    const page = await context.newPage();
    await page.goto(daemon.url);
    await page.locator('.client-session[data-web="true"] .client-session-button').click();
    const panel = page.locator(".web-panel");
    await expect(panel.getByText("Расширение подключено", { exact: true })).toBeVisible();
    const question = panel.getByLabel("Вопрос", { exact: true });
    const answers = panel.locator(".web-message[data-role=answer]");
    const shot = async (name: string) => {
      if (process.env["ACONSOLE_SHOTS"]) await page.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/${name}.png` });
    };

    // The model asks for the photo; it comes as the same bytes, without a click.
    const photo = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a,
      ...Array.from({ length: 256_000 }, (_, index) => index % 256)]);
    const opened = context.waitForEvent("page");
    await question.fill("Что на фото?");
    await question.press("Enter");
    const gemini = await opened;
    await expect(answers).toHaveCount(2, { timeout: 60_000 });
    await expect(answers.nth(0)).toContainText("Прочитан файл · photo.png · передан файлом");
    await expect(answers.nth(0)).not.toContainText("\"tool\"");
    await expect(answers.nth(1)).toContainText(`Получено photo.png:${photo.length}:${sum(photo)}`);
    await expect(gemini.locator("user-query").first()).toContainText("# Инструменты AConsole");
    await shot("work-photo");

    // A file of the person goes to another site together with the conversation.
    const own = Buffer.from("\u0000свой файл\u00ff", "latin1");
    await panel.getByLabel("Файлы к вопросу").setInputFiles({ name: "моё.bin", mimeType: "application/octet-stream", buffer: own });
    await expect(panel.getByLabel("Файлы вопроса")).toContainText("моё.bin");
    await panel.getByLabel("Сайт", { exact: true }).selectOption("chatgpt");
    await expect(panel).toContainText("ChatGPT получит эту переписку");
    await panel.getByLabel("Отправлять и забирать ответ автоматически").check();
    const other = context.waitForEvent("page");
    await question.fill("А здесь?");
    await question.press("Enter");
    const chatgpt = await other;
    await expect(answers).toHaveCount(3, { timeout: 60_000 });
    await expect(answers.nth(2)).toContainText(`Второй сайт: моё.bin:${own.length}:${sum(own)}`);
    await expect(chatgpt.locator("[data-message-author-role=user]")).toContainText("Что на фото?");
    await shot("work-other");

    // A document made by the site: downloaded there, it is under the answer here.
    await chatgpt.bringToFront();
    await chatgpt.locator("#get").click();
    await expect(chatgpt.getByRole("status")).toContainText("в сессии AConsole", { timeout: 15_000 });
    await page.bringToFront();
    const received = answers.nth(2).getByLabel("Файлы ответа");
    await expect(received.locator("li")).toHaveCount(1);
    await received.getByRole("button", { name: "Сохранить в проект" }).click();
    await received.getByLabel("Путь в проекте").fill("docs/новый/отчёт.pdf");
    await shot("work-received");
    await received.getByRole("button", { name: "Сохранить", exact: true }).click();
    await expect(received).toContainText("Сохранено в проект: docs/новый/отчёт.pdf");

    // Back on the first site: its own dialog, only what it has missed.
    await panel.getByLabel("Сайт", { exact: true }).selectOption("gemini");
    await expect(panel).toContainText("Gemini продолжит свой диалог");
    await question.fill("Сравни");
    await question.press("Enter");
    await expect(answers).toHaveCount(4, { timeout: 60_000 });
    const missed = gemini.locator("user-query").last();
    await expect(missed).toContainText("Второй сайт:");
    await expect(missed).not.toContainText("Что на фото?");
    await expect(missed).not.toContainText("# Инструменты AConsole");
    await expect(answers.nth(3)).toContainText(/Получено .*моё\.bin/);
    // The other site's document goes along with its answer.
    await expect(answers.nth(3)).toContainText(":4:399");
    await expect(panel.locator(".web-tokens").last()).toContainText("≈");
    await shot("work-back");

    await page.locator('.shell-tab[data-panel="tokens"]').click();
    const usage = page.locator(".web-usage");
    await expect(usage.locator("tbody tr")).toHaveCount(2);
    await expect(usage.locator("tbody tr", { hasText: "Gemini" })).toContainText(/Gemini21/);
    await usage.scrollIntoViewIfNeeded();
    await shot("work-tokens");
  } finally {
    await context?.close();
    await daemon.stop();
    sites.close();
    rmSync(folder, { recursive: true, force: true });
  }
});
