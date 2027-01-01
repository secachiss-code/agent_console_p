/** The real companion in a real Chromium, between a real daemon and imitated sites. */
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:https";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium, expect, test, type Page } from "@playwright/test";
import { startDaemon } from "./web_daemon";

/** Like Gemini: a rich field that takes a paste itself and eats the markup, and an answer written in parts. */
const GEMINI = `<!doctype html><main><rich-textarea>
  <div class="ql-editor" contenteditable="true" role="textbox" style="min-height:40px;white-space:pre-wrap"></div>
</rich-textarea><button class="send-button" disabled>Send</button><div id="asked"></div><div id="log"></div></main><script>
  const field = document.querySelector(".ql-editor");
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    field.replaceChildren(...event.clipboardData.getData("text/plain").split("\\n").map((line) => {
      setTimeout(() => { document.querySelector(".send-button").disabled = false; }, 600);
      const row = document.createElement("p"); row.textContent = line.replace(/^\\d+\\. |\\*\\*/g, ""); return row;
    }));
  });
  const send = document.querySelector(".send-button");
  // Earlier answers of an opened dialog come late, like on the real site.
  let sent = Number(/dialog(\\d+)/.exec(location.pathname)?.[1] ?? 0);
  const old = sent;
  setTimeout(() => { for (let n = 1; n <= old; n += 1) write(n); }, 1500);
  field.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); ask(); }
  });
  send.addEventListener("click", ask);
  function ask() {
    sent += 1;
    // The question shows in the conversation: the only proof for AConsole that it went.
    const query = document.createElement("user-query");
    query.style.display = "block";
    query.append(...field.childNodes);
    log.append(query);
    asked.replaceChildren(...query.cloneNode(true).childNodes);
    send.disabled = true;
    history.pushState({}, "", "/app/dialog" + sent);
    const answer = write(sent);
    const whole = answer.innerHTML;
    answer.innerHTML = "<p>Думаю</p>";
    setTimeout(() => { answer.innerHTML = whole; }, 1500);
  }
  function write(number) {
    const answer = document.createElement("message-content");
    answer.style.display = "block";
    answer.innerHTML = '<h2>Вывод ' + number + '</h2><p>Брать <b>NATS</b>: <a href="https://nats.io/a_(b)">NATS docs</a>.</p>' +
      '<ul><li>быстро<ul><li>очень</li></ul></li><li>просто</li></ul><button>Copy</button>' +
      '<table><tr><th>Имя</th><th>A|B</th></tr><tr><td>NATS</td><td>1</td></tr></table>' +
      '<pre><code class="language-sh">nats  sub\\n  x</code></pre>';
    log.append(answer);
    return answer;
  }
</script>`;

/** Like ChatGPT: a paste of a long text would become a file instead of text. */
const CHATGPT = `<!doctype html><div id="prompt-textarea" contenteditable="true" role="textbox" style="min-height:40px;white-space:pre-wrap"></div>
<button data-testid="send-button">Send</button><div id="file"></div><div id="log"></div><script>
  const field = document.querySelector("#prompt-textarea");
  field.addEventListener("paste", (event) => {
    if (event.clipboardData.getData("text/plain").length < 2500) return;
    event.preventDefault();
    file.textContent = "file";
  });
  document.querySelector("button").addEventListener("click", () => {
    const query = document.createElement("div");
    query.dataset.messageAuthorRole = "user";
    query.style.whiteSpace = "pre-wrap";
    query.textContent = field.innerText;
    log.innerHTML = '<div data-message-author-role="assistant"><div class="markdown"><p>Знаков: ' +
      field.innerText.replace(/[^а-я]/g, "").length + '</p></div></div>';
    log.prepend(query);
    history.pushState({}, "", "/c/1");
    field.replaceChildren();
  });
</script>`;

/** Like DeepSeek: a plain field, here with text of the person in it. */
const DEEPSEEK = `<!doctype html><textarea id="chat-input" rows="5">моё</textarea><div id="log"></div><script>
  const field = document.querySelector("textarea");
  field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    log.innerHTML = '<div class="ds-markdown"><p>Первая часть</p><p id="second">Вторая часть.<span class="citation">msk.t2+1</span> <a href="https://b.dev/"><span class="citation">b+1</span></a></p></div>';
  });
</script>`;

/** Both sites on loopback; a page started by the companion is too early for a Playwright route. */
function imitate(folder: string): Server {
  const [key, cert] = [join(folder, "key.pem"), join(folder, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
    "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  return createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
    response.setHeader("content-type", "text/html; charset=utf-8");
    const host = request.headers.host;
    response.end(host === "gemini.google.com" ? GEMINI : host === "chatgpt.com" ? CHATGPT : DEEPSEEK);
  });
}

async function openPanel(page: Page): Promise<void> {
  await expect(page.getByText("Готово", { exact: true })).toBeVisible();
  await page.locator(".client-session-button", { hasText: "Web work" }).click();
  const panel = page.locator(".web-panel");
  if (!await panel.isVisible()) await page.locator('.shell-tab[data-panel="web"]').click();
  await expect(panel.getByLabel("Вопрос", { exact: true })).toBeVisible();
}

test("the companion puts the text into the site and brings the answer back", async () => {
  test.setTimeout(420_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-companion-"));
  const sites = imitate(folder);
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  const plain = await chromium.launch();
  let context;
  try {
    // Without the companion the panel says where to take it; this also prepares the folder.
    const first = await plain.newPage();
    await first.goto(daemon.url);
    await expect(first.getByText("Готово", { exact: true })).toBeVisible();
    await first.getByRole("button", { name: /Новая сессия/ }).first().click();
    await first.getByRole("textbox", { name: /Название сессии/ }).fill("Web work");
    await first.getByRole("button", { name: /Создать сессию/ }).click();
    await openPanel(first);
    await first.getByText("Расширение для вставки и возврата ответа: не подключено").click();
    const companion = await first.getByLabel("Папка расширения").inputValue();
    expect(companion).toBe(join(folder, "data/aconsole/companion"));
    await expect(first.getByRole("button", { name: /^Отправить в/ })).toBeHidden();
    if (process.env["ACONSOLE_SHOTS"]) await first.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/companion-install.png` });
    await plain.close();

    context = await chromium.launchPersistentContext(join(folder, "profile"), {
      channel: "chromium",
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        // No name resolves to the network: the real sites must never see this test.
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
    let page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    const panel = () => page.locator(".web-panel");
    await expect(panel().getByText("Расширение подключено", { exact: true })).toBeVisible();

    const question = () => panel().getByLabel("Вопрос", { exact: true });
    const messages = () => panel().locator(".web-message");
    const sites = () => context!.pages().filter((item) => item.url().startsWith("https://"));
    const auto = () => panel().getByLabel("Отправлять и забирать ответ автоматически");
    const shot = async (name: string, target: Page) => {
      if (process.env["ACONSOLE_SHOTS"]) await target.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/${name}.png` });
    };

    // One Enter in AConsole: the site opens, gets the text, answers, and the answer is here.
    await expect(auto()).toBeChecked();
    const kit = () => panel().locator(".web-kit > summary");
    await kit().click();
    await panel().getByLabel("Обзор технологии").check();
    await expect(kit()).toContainText("Скиллы: Обзор технологии");
    const worker = context.serviceWorkers()[0] ?? await context.waitForEvent("serviceworker");
    // Playwright's headless pages may both look visible. Ask the extension which tab is selected.
    const activeTab = () => worker.evaluate(async () => {
      const api = (globalThis as unknown as {
        chrome: { tabs: { query(options: { active: boolean }): Promise<{ id: number }[]> } };
      }).chrome;
      return (await api.tabs.query({ active: true })).map((tab) => tab.id);
    });
    const appTabs = await activeTab();
    const opened = context.waitForEvent("page");
    await question().fill("Сравнить очереди и <b>выбрать</b>");
    await question().press("Enter");
    const site = await opened;
    expect(await activeTab()).toEqual(appTabs);
    await expect(messages()).toHaveCount(2, { timeout: 30_000 });
    await expect(messages().nth(0).locator(".web-message-text")).toHaveText("Сравнить очереди и <b>выбрать</b>");
    expect(sites()).toHaveLength(1);
    expect(await activeTab()).toEqual(appTabs);
    await expect(messages().nth(1).getByRole("heading", { name: "Вывод 1" })).toBeVisible();
    await expect(messages().nth(1).locator("th", { hasText: "A|B" })).toBeVisible();
    await expect(messages().nth(1)).toContainText("nats  sub");
    await expect(messages().nth(1).locator('a[href^="https://nats.io/a_"]')).toBeVisible();
    await expect(site.locator("#asked p").first()).toHaveText("# Обзор технологии");
    expect(await page.evaluate(() => document.visibilityState)).toBe("visible");

    // The next question: the same tab, the same conversation, only the new answer.
    await question().fill("А подробнее?");
    await question().press("Enter");
    await expect(messages()).toHaveCount(4, { timeout: 30_000 });
    await expect(messages().nth(3).getByRole("heading", { name: "Вывод 2" })).toBeVisible();
    await expect(site.locator("#asked")).toHaveText("А подробнее?");
    expect(sites()).toHaveLength(1);
    expect(await activeTab()).toEqual(appTabs);
    await expect(panel().locator(".web-list li")).toHaveCount(1);
    await shot("chat", page);

    // The tab was closed: the saved conversation opens again and its old answers stay old.
    await site.close();
    const again = context.waitForEvent("page");
    await question().fill("И ещё?");
    await question().press("Enter");
    const back = await again;
    expect(await activeTab()).toEqual(appTabs);
    await expect(messages()).toHaveCount(6, { timeout: 40_000 });
    expect(back.url()).toContain("/app/dialog");
    await expect(messages().nth(5).getByRole("heading", { name: "Вывод 3" })).toBeVisible();

    // Another conversation with this site takes the same tab, not one more.
    await panel().getByRole("button", { name: "+ Новый диалог" }).click();
    await expect(messages()).toHaveCount(0);
    await question().fill("Другое");
    await question().press("Enter");
    await expect(messages()).toHaveCount(2, { timeout: 30_000 });
    await expect(messages().nth(1).getByRole("heading", { name: "Вывод 1" })).toBeVisible();
    expect(sites()).toHaveLength(1);
    expect(await activeTab()).toEqual(appTabs);
    await expect(panel().locator(".web-list li")).toHaveCount(2);

    // An answer that comes while AConsole is closed waits for it.
    await question().fill("Пока закрыто");
    await question().press("Enter");
    await expect(back.getByRole("status")).toContainText("Сайт отвечает", { timeout: 30_000 });
    await page.close();
    await expect(back.getByRole("status")).toContainText("Ответ передан", { timeout: 30_000 });
    page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    await expect(messages()).toHaveCount(4, { timeout: 15_000 });

    // A question asked on the site by the person is not taken for an answer of AConsole.
    await back.locator(".ql-editor").press("Enter");
    await expect(back.locator("message-content")).toHaveCount(3);
    await page.waitForTimeout(8000);
    await expect(messages()).toHaveCount(4);

    // Where the terms are against it a person sends and takes; their own text is not touched.
    await panel().getByRole("button", { name: "+ Новый диалог" }).click();
    // Without skills and tools the site gets the question alone.
    await kit().click();
    await panel().getByLabel("Обзор технологии").uncheck();
    await expect(kit()).toContainText("Скиллы: нет");
    await panel().getByLabel("Модель может читать проект").uncheck();
    await expect(kit()).toContainText("Инструменты: выключены");
    await panel().getByLabel("Сайт", { exact: true }).selectOption("deepseek");
    await expect(auto()).not.toBeChecked();
    await expect(panel()).toContainText("Условия DeepSeek запрещают");
    const beforeManual = await activeTab();
    const next = context.waitForEvent("page");
    await question().fill("Вопрос");
    await question().press("Enter");
    const other = await next;
    await expect(other.getByRole("status")).toContainText("уже что-то есть");
    await expect(other.locator("textarea")).toHaveValue("моё");
    await expect(panel().locator(".web-live")).toContainText("в поле сайта уже есть текст");
    expect(await activeTab()).toEqual(beforeManual);
    await panel().getByRole("button", { name: "Показать вкладку" }).click();
    await expect.poll(activeTab).not.toEqual(beforeManual);
    await other.getByRole("button", { name: "Вставить" }).click();
    await expect(other.locator("textarea")).toHaveValue("Вопрос");
    await expect(other.getByRole("status")).toContainText("отправьте сами");
    await other.locator("textarea").press("Enter");
    await expect(other.getByRole("status")).toContainText("Ответ готов", { timeout: 30_000 });
    await expect(panel().locator(".web-live")).toContainText("Забрать ответ");
    await shot("companion-site", other);
    await other.locator("#second").selectText();
    await other.getByRole("button", { name: "Забрать ответ" }).click();
    await expect(messages().locator(".web-message-text")).toHaveText(["Вопрос", /Вторая часть\. \(msk\.t2\+1\) b\+1/]);
    await expect(messages().nth(1)).not.toContainText("Первая часть");

    await page.bringToFront();

    // A long text stays a text, where the site would make a file of a paste.
    await panel().getByRole("button", { name: "+ Новый диалог" }).click();
    await panel().getByLabel("Сайт", { exact: true }).selectOption("chatgpt");
    await expect(panel()).toContainText("Условия OpenAI запрещают");
    await auto().check();
    await question().fill("абвгд ежз\n\n".repeat(400));
    const long = context.waitForEvent("page");
    await question().press("Enter");
    await expect(messages().nth(1)).toHaveText(/Знаков: 3200/, { timeout: 30_000 });
    await expect((await long).locator("#file")).toBeEmpty();
  } finally {
    await context?.close();
    await plain.close();
    sites.closeAllConnections();
    sites.close();
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});

/** Sites that make delivery hard; each host behaves in one way. */
const HARD: Readonly<Record<string, string>> = {
  // The send button wakes up late; the question shows in the conversation.
  "www.perplexity.ai": `<!doctype html><textarea id="ask-input" rows="4"></textarea>
<button data-testid="submit-button" disabled>Ask</button><div id="log"></div><script>
  const field = document.querySelector("textarea");
  const button = document.querySelector("button");
  field.addEventListener("input", () => { setTimeout(() => { button.disabled = false; }, 2500); });
  button.addEventListener("click", () => {
    const query = document.createElement("div");
    query.className = "group/query";
    query.textContent = field.value;
    field.value = "";
    log.append(query);
    const answer = document.createElement("div");
    answer.id = "markdown-content-" + log.children.length;
    answer.textContent = "Поздняя кнопка сработала.";
    log.append(answer);
  });
</script>`,
  // The field changes digits as they are typed.
  "chat.z.ai": `<!doctype html><textarea id="chat-input" rows="4"></textarea><script>
  const field = document.querySelector("textarea");
  field.addEventListener("input", () => { field.value = field.value.replace(/7/g, "1"); });
</script>`,
  // The question is lost after the click: nothing shows.
  "www.kimi.com": `<!doctype html><div class="chat-input-editor" contenteditable="true" role="textbox"
  style="min-height:40px;white-space:pre-wrap"></div><div class="send-button-container">Send</div><script>
  const field = document.querySelector(".chat-input-editor");
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    field.textContent = event.clipboardData.getData("text/plain");
  });
</script>`,
  // Redesigned: the question has unknown classes, and a list of chats and a hint repeat it at once.
  "gemini.google.com": `<!doctype html><nav id="chats"></nav><textarea id="field" rows="4"></textarea>
<div role="listbox" id="hints"></div><button aria-label="Send message">Send</button><div id="log"></div><script>
  field.addEventListener("input", () => { hints.textContent = field.value; });
  document.querySelector("button").addEventListener("click", () => {
    const query = document.createElement("section");
    query.innerHTML = "<div><span></span><button>Edit</button></div>";
    query.querySelector("span").textContent = field.value;
    chats.textContent = field.value;
    field.value = hints.textContent = "";
    log.append(query);
    setTimeout(() => {
      const answer = document.createElement("message-content");
      answer.style.display = "block";
      answer.textContent = "Ответ нового дизайна.";
      log.append(answer);
    }, 6000);
  });
</script>`,
  // The question is shown shortened: only the answer proves that it went.
  "chat.deepseek.com": `<!doctype html><textarea id="chat-input" rows="4"></textarea><div id="log"></div><script>
  const field = document.querySelector("textarea");
  field.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    field.value = "";
    log.innerHTML = '<p>Дли…</p><div class="ds-markdown">Ответ без вопроса.</div>';
  });
</script>`,
  // The conversation opens as a new page after the click.
  "chatgpt.com": `<!doctype html><textarea rows="4"></textarea><button data-testid="send-button">Send</button>
<div id="log"></div><script>
  const field = document.querySelector("textarea");
  const asked = new URLSearchParams(location.search).get("q");
  if (asked !== null) {
    log.innerHTML = '<p></p><div data-message-author-role="assistant">Ответ на новой странице.</div>';
    log.firstChild.textContent = asked;
  }
  document.querySelector("button").addEventListener("click", () => {
    location.href = "/c/1?q=" + encodeURIComponent(field.value);
  });
</script>`,
  // The answer is larger than one command of AConsole.
  "claude.ai": `<!doctype html><div data-testid="chat-input" contenteditable="true" role="textbox"
  style="min-height:40px;white-space:pre-wrap"></div><button aria-label="Send message">Send</button><div id="log"></div><script>
  const field = document.querySelector("[data-testid=chat-input]");
  field.addEventListener("paste", (event) => {
    event.preventDefault();
    field.textContent = event.clipboardData.getData("text/plain");
  });
  document.querySelector("button").addEventListener("click", () => {
    const query = document.createElement("div");
    query.dataset.testid = "user-message";
    query.textContent = field.textContent;
    field.textContent = "";
    const answer = document.createElement("div");
    answer.className = "font-claude-response";
    answer.textContent = "длинный ответ ".repeat(25000);
    log.append(query, answer);
  });
</script>`,
};

test("hard sites: a late button, new markup, spoilt digits, a lost question and an answer too large", async () => {
  test.setTimeout(420_000);
  const folder = mkdtempSync(join(tmpdir(), "aconsole-hard-"));
  const [key, cert] = [join(folder, "key.pem"), join(folder, "cert.pem")];
  execFileSync("openssl", ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2",
    "-subj", "/CN=localhost", "-keyout", key, "-out", cert], { stdio: "ignore" });
  const sites = createServer({ key: readFileSync(key), cert: readFileSync(cert) }, (request, response) => {
    response.setHeader("content-type", "text/html; charset=utf-8");
    response.end(HARD[request.headers.host ?? ""] ?? "<!doctype html><p>nothing</p>");
  });
  const port = await new Promise<number>((ready) => {
    sites.listen(0, "127.0.0.1", () => { ready((sites.address() as AddressInfo).port); });
  });
  const daemon = await startDaemon(folder, "/bin/true");
  const plain = await chromium.launch();
  let context;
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

    context = await chromium.launchPersistentContext(join(folder, "profile"), {
      channel: "chromium",
      args: [`--disable-extensions-except=${companion}`, `--load-extension=${companion}`,
        `--host-resolver-rules=MAP * 127.0.0.1:${port}, EXCLUDE 127.0.0.1`, "--ignore-certificate-errors"],
    });
    const page = await context.newPage();
    await page.goto(daemon.url);
    await openPanel(page);
    const panel = page.locator(".web-panel");
    await expect(panel.getByText("Расширение подключено", { exact: true })).toBeVisible();
    const live = panel.locator(".web-live");
    const fixes = panel.locator(".web-fixes");
    // This is about delivery: the question goes without the rules of the tools.
    await panel.locator(".web-kit > summary").click();
    await panel.getByLabel("Модель может читать проект").uncheck();
    await expect(panel.locator(".web-kit > summary")).toContainText("Инструменты: выключены");
    const ask = async (site: string, text: string, auto: boolean) => {
      await panel.getByRole("button", { name: "+ Новый диалог" }).click();
      await panel.getByLabel("Сайт", { exact: true }).selectOption(site);
      const box = panel.getByLabel("Отправлять и забирать ответ автоматически");
      if (auto) await box.check();
      const opened = context!.waitForEvent("page");
      await panel.getByLabel("Вопрос", { exact: true }).fill(text);
      await panel.getByLabel("Вопрос", { exact: true }).press("Enter");
      return opened;
    };

    // A late button is waited for; the question counts as sent when the site shows it.
    const late = await ask("perplexity", "Порт 8080?", true);
    await expect(panel.locator(".web-message-text")).toHaveText(["Порт 8080?", /Поздняя кнопка сработала/], { timeout: 30_000 });
    await late.close();

    // A site whose question we no longer recognise by its marks gives the answer back all the same,
    // well before the minute after which a person would have to decide.
    const fresh = await ask("gemini", "Что такое интернет?", true);
    await expect(fresh.getByRole("status")).toContainText("Вопрос на сайте", { timeout: 20_000 });
    await expect(panel.locator(".web-message-text")).toHaveText(["Что такое интернет?", /Ответ нового дизайна/], { timeout: 30_000 });
    // The same conversation goes on with another model, which gets everything said before.
    await panel.getByLabel("Сайт", { exact: true }).selectOption("claude");
    await expect(panel.locator(".web-message")).toHaveCount(2);
    await panel.getByLabel("Отправлять и забирать ответ автоматически").check();
    const next = context.waitForEvent("page");
    await panel.getByLabel("Вопрос", { exact: true }).fill("А минусы?");
    await panel.getByLabel("Вопрос", { exact: true }).press("Enter");
    const other = await next;
    const asked = other.locator("[data-testid=user-message]");
    await expect(asked).toContainText("Ответ модели Gemini:", { timeout: 30_000 });
    await expect(asked).toContainText("Ответ нового дизайна.");
    await expect(asked).toContainText(/А минусы\?$/);
    await expect(panel.locator(".web-message[data-role=question]")).toHaveText([/Что такое интернет\?/, /А минусы\?/]);
    await expect(panel.locator(".web-place")).toHaveText(["Gemini", "Claude"]);
    if (process.env["ACONSOLE_SHOTS"]) await page.screenshot({ path: `${process.env["ACONSOLE_SHOTS"]}/moved.png` });
    await other.close();
    await fresh.close();
    const short = await ask("deepseek", "Длинный вопрос?", true);
    await expect(panel.locator(".web-message-text")).toHaveText(["Длинный вопрос?", /Ответ без вопроса/], { timeout: 40_000 });
    await short.close();
    const moved = await ask("chatgpt", "Новая страница?", true);
    await expect(panel.locator(".web-message-text")).toHaveText(["Новая страница?", /Ответ на новой странице/], { timeout: 40_000 });
    await moved.close();

    // Spoilt digits are never sent; closed before any click, the question may be prepared again.
    const spoilt = await ask("zai", "Порт 8787?", false);
    await expect(live).toContainText("текст не вставился", { timeout: 20_000 });
    await expect(spoilt.locator("textarea")).toHaveValue("Порт 8181?");
    await spoilt.close();
    const again = context.waitForEvent("page");
    await fixes.getByRole("button", { name: "Подготовить заново" }).click();
    const retry = await again;
    await expect(live).toContainText("текст не вставился", { timeout: 20_000 });
    await retry.close();
    await fixes.getByRole("button", { name: "Отменить вопрос" }).click();
    await expect(fixes.getByRole("button")).toHaveCount(0);

    // Closed after the click and before the site showed the question: a person decides, nothing is sent again.
    const lost = await ask("kimi", "Куда делся вопрос?", true);
    // The pause before sending is random and may be 20 s and more.
    await expect(lost.getByRole("status")).toContainText("Отправляю", { timeout: 60_000 });
    // Closed only once the daemon has granted the click: before that the question is not sent at all.
    await expect(fixes.getByRole("button", { name: "Открыть беседу" })).toBeVisible({ timeout: 20_000 });
    await lost.close();
    await expect(live).toContainText("неизвестно, ушёл ли вопрос", { timeout: 20_000 });
    await expect(fixes.getByRole("button", { name: "Закрыть беседу (вопросов: 1)" })).toBeVisible();
    await fixes.getByRole("button", { name: "Вопрос не ушёл" }).click();
    await expect(fixes.getByRole("button", { name: "Скопировать и открыть сайт" })).toBeVisible();
    await expect(fixes.getByRole("button", { name: "Подготовить заново" })).toHaveCount(0);
    expect(context.pages().filter((item) => item.url().includes("kimi"))).toHaveLength(0);

    // An answer larger than a command stays in the companion; the person takes a part of it.
    const large = await ask("claude", "Напиши много", true);
    await expect(large.getByRole("status")).toContainText("Ответ больше 240 КБ", { timeout: 40_000 });
    await expect(large.getByRole("button", { name: "Забрать ответ" })).toBeVisible();
    await expect(live).toContainText("Ответ больше 240 КБ");
  } finally {
    await context?.close();
    await plain.close();
    sites.closeAllConnections();
    sites.close();
    await daemon.stop();
    rmSync(folder, { recursive: true, force: true });
  }
});
