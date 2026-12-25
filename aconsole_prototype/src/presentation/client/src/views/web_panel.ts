import { settingsLink } from "../ui/glass";
import { pendingAsks, type AskParams, type PendingAsks } from "../store/pending_asks";
import type {
  WebMessageView, WebModeView, WebProviderView, WebState, WebTaskView,
} from "../contracts/web";
import type { WebQuestionView, WebSource } from "../contracts/web_queue";
import { tooLarge, type CompanionLink } from "../store/companion_link";
import { messageOf } from "../store/project_state_follower";
import { currentDialog, webNeedsPerson, webProgress } from "../store/web_sessions";
import type { JsonValue, WsClient } from "../transport/ws_client";
import { renderSafeMarkdown } from "./concept_view";
import type { WebCallView, WebSavedFile } from "../contracts/web_work";
import { WebFileShelf } from "./web_file_shelf";
import { WebKit } from "./web_kit";
import { callList, estimated, fileChips, RESULTS, sentLine, withoutCalls } from "./web_message_parts";
import { receivedFiles } from "./web_received_files";
import type { WorkspaceKey } from "./shell_view";

/** Decisions of a person about the head question, by its state. */
const FIXES: Readonly<Record<string, readonly (readonly [string, string])[]>> = {
  approval: [["cancel", "Отменить вопрос"]],
  queued: [["cancel", "Отменить вопрос"]],
  preparing: [["cancel", "Отменить вопрос"]],
  needs_user: [["resume_preparation", "Подготовить заново"], ["send_manually", "Скопировать и открыть сайт"],
    ["confirm_sent", "Вопрос ушёл"], ["cancel", "Отменить вопрос"]],
  submitting: [["open", "Открыть беседу"]],
  uncertain: [["open", "Открыть беседу"], ["confirm_sent", "Вопрос ушёл"], ["confirm_not_sent", "Вопрос не ушёл"],
    ["close_dialog", "Закрыть беседу"]],
  sent: [["finish_without_answer", "Закончить без ответа"]],
};

type Method = "web.list" | "web.read" | "web.ask" | "web.open" | "web.import" | "web.keep" |
  "web.verify" | "web.delete" | "web.configure" | "web.resolve";

/** What was typed and not sent, and the conversation on screen: both survive a rebuild. */
interface Draft {
  readonly task: string | null;
  readonly provider: string;
  readonly mode: string;
  readonly text: string;
}

/** Links of copied HTML: the plain text of a page has their captions without addresses. */
export function linksOf(html: string): WebSource[] {
  const found = new Map<string, string>();
  const page = new DOMParser().parseFromString(html, "text/html");
  page.querySelectorAll("a[href]").forEach((link) => {
    const url = link.getAttribute("href") ?? "";
    if (/^https?:\/\//.test(url) && !found.get(url)) {
      found.set(url, (link.textContent ?? "").trim().slice(0, 300));
    }
  });
  return [...found].map(([url, title]) => ({ url, title }));
}

export function modeNote(mode: WebModeView): string {
  if (mode.available !== null) return mode.available ? "работает" : "недоступен";
  return mode.documented ? "в документации" : "проверить в аккаунте";
}

/**
 * Conversations of one session with the sites on which a person has accounts.
 *
 * In a Web session it is the session itself: one conversation, which may move to
 * another site. Next to an agent it holds the dialogs of that agent and the
 * person's own ones; dialogs of concepts belong to the project and show there too.
 */
export class WebPanel {
  private readonly doc: Document;
  private readonly note: HTMLElement;
  private readonly sites: HTMLElement;
  private readonly tasks: HTMLElement;
  private readonly history: HTMLElement;
  private readonly search: HTMLInputElement;
  private readonly count: HTMLElement;
  private readonly empty: HTMLElement;
  private readonly heading: HTMLElement;
  private readonly deliveryHint: HTMLElement;
  private readonly install: HTMLDetailsElement;
  private readonly head: HTMLElement;
  private readonly choices: HTMLElement;
  private readonly provider: HTMLSelectElement;
  private readonly mode: HTMLSelectElement;
  private readonly hint: HTMLElement;
  private readonly chat: HTMLElement;
  private readonly live: HTMLElement;
  private readonly fixes: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly autoSend: HTMLInputElement;
  private readonly autoRow: HTMLElement;
  private readonly terms: HTMLElement;
  private readonly submit: HTMLButtonElement;
  private readonly manual: HTMLDetailsElement;
  private readonly answer: HTMLTextAreaElement;
  private readonly answerFor: HTMLElement;
  private readonly link: HTMLInputElement;
  private readonly remove: HTMLButtonElement;
  private readonly shelf: WebFileShelf;
  private readonly kit: WebKit;
  private readonly actions: HTMLButtonElement[];
  private readonly unsubscribe: () => void;
  private readonly key: string;
  private readonly session: string;
  private links: WebSource[] = [];
  private state: WebState | null = null;
  private messages: readonly WebMessageView[] = [];
  /** What was said on the other sites of this conversation. */
  private earlier: readonly WebMessageView[] = [];
  private calls: readonly WebCallView[] = [];
  /** A choice of automatic work the daemon has not confirmed yet. */
  private wanted: { readonly site: string; readonly auto: boolean } | null = null;
  private questions: readonly WebQuestionView[] = [];
  private current: string | null = null;
  private drawn = "";
  private received = 0;
  private disposed = false;

  constructor(host: HTMLElement, private readonly client: WsClient, scope: WorkspaceKey,
    private readonly companion: CompanionLink | null = null, private readonly own = false) {
    this.asks = pendingAsks(client);
    this.doc = host.ownerDocument;
    this.key = `aconsole.web.${scope.projectId}.${scope.sessionId}`;
    this.session = scope.sessionId;
    const root = this.el("div", "web-panel");
    this.note = this.el("p", "web-note");
    this.note.setAttribute("role", "status");
    this.install = this.el("details", "web-sites web-install");
    const accounts = this.el("details", "web-sites");
    this.sites = this.el("ul");
    const accountsTitle = this.el("summary");
    const accountsLabel = this.el("span", "web-accounts");
    accountsLabel.append(this.doc.createTextNode("Сайты и режимы"), this.text("span", " в ваших аккаунтах", "sr-only"));
    accountsTitle.append(accountsLabel);
    accounts.append(accountsTitle,
      this.text("p", "Сайты открываются в отдельном профиле браузера: войдите один раз, " +
        "входы сохранятся. Отметьте, какие режимы действительно есть.", "settings-hint"),
      this.button("Открыть AConsole в этом браузере", () => { void this.run(() =>
        this.send("web.open", {})); }), this.sites);

    const tools = this.el("div", "web-toolbar");
    const create = this.button("+ Новый диалог", () => {
      void this.run(() => this.choose(null));
      this.input.focus();
    });
    create.className = "web-new";
    create.hidden = own;
    tools.append(create, accounts, this.install, settingsLink(this.doc, "web", "Web"));

    this.history = this.el("nav", "web-list");
    this.history.setAttribute("aria-label", "Диалоги Web");
    this.history.hidden = true;
    const heading = this.text("h3", own ? "Сайты беседы" : "Диалоги");
    this.count = this.el("span");
    heading.append(this.count);
    this.search = this.el("input", "web-search");
    this.search.type = "search";
    this.search.placeholder = "Поиск диалогов";
    this.search.setAttribute("aria-label", "Поиск по названию или сайту");
    this.search.addEventListener("input", () => { this.drawHistory(); });
    this.search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") this.tasks.querySelector("button")?.focus();
    });
    this.tasks = this.el("ul");
    this.empty = this.text("p", "Диалогов не найдено", "settings-hint");
    this.history.append(heading, this.search, this.tasks, this.empty);

    this.heading = this.text("h2", "Новый вопрос", "web-title");
    this.head = this.el("div", "web-head");
    this.provider = this.el("select");
    this.mode = this.el("select");
    this.hint = this.el("p", "settings-hint");
    this.choices = this.el("div", "web-choices");
    this.choices.append(this.field("Сайт", this.provider), this.field("Режим", this.mode));
    this.provider.addEventListener("change", () => { this.modes(); this.render(); });
    this.mode.addEventListener("change", () => { this.render(); });
    this.remove = this.button("Удалить диалог", () => { this.askRemove(); });
    // A Web session is deleted as any other: from its row.
    this.remove.hidden = own;

    this.chat = this.el("div", "web-chat");
    this.chat.hidden = true;
    this.chat.setAttribute("role", "log");
    this.chat.setAttribute("aria-label", "Диалог");
    this.live = this.el("span");
    this.live.setAttribute("role", "status");
    this.fixes = this.el("span", "web-fixes");
    const line = this.el("div", "web-live");
    line.append(this.live, this.fixes);

    const form = this.el("form", "web-form");
    form.addEventListener("submit", (event) => { event.preventDefault(); void this.run(() => this.ask()); });
    this.input = this.el("textarea");
    this.input.rows = 3;
    this.input.setAttribute("aria-label", "Вопрос");
    this.input.setAttribute("aria-description", "Enter — отправить, Shift+Enter — новая строка");
    this.input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      form.requestSubmit();
    });
    this.autoSend = this.el("input");
    this.autoSend.type = "checkbox";
    this.autoSend.addEventListener("change", () => {
      const wanted = { site: this.siteId(), auto: this.autoSend.checked };
      this.wanted = wanted;
      void this.run(() => this.send("web.configure", { provider_id: wanted.site, auto: wanted.auto })
        .finally(() => { if (this.wanted === wanted) { this.wanted = null; this.render(); } }));
    });
    this.autoRow = this.field("Отправлять и забирать ответ автоматически", this.autoSend);
    this.autoRow.className = "web-auto";
    this.terms = this.el("p", "settings-hint");
    this.submit = this.text("button", "Отправить", "web-primary");
    this.submit.type = "submit";
    const buttons = this.el("div", "web-actions");
    this.shelf = new WebFileShelf(this.doc, client, this.session, (text, failed) => { this.say(text, failed); });
    this.shelf.listen(this.input);
    this.kit = new WebKit(this.doc, client, this.session, () => this.send("web.list", {}));
    buttons.append(this.shelf.button, this.shelf.picker, this.autoRow, this.submit);
    const composer = this.el("div", "web-composer");
    composer.append(this.shelf.root, this.input, buttons);
    this.deliveryHint = this.el("p", "settings-hint");
    form.append(this.choices, this.hint, composer, this.deliveryHint, this.terms, this.kit.root);
    form.addEventListener("input", () => { this.keepDraft(); });
    form.addEventListener("change", () => { this.keepDraft(); });

    this.answer = this.el("textarea");
    this.answer.rows = 5;
    this.answer.addEventListener("paste", (event) => {
      this.links.push(...linksOf(event.clipboardData?.getData("text/html") ?? ""));
    });
    this.link = this.el("input");
    this.link.type = "url";
    this.link.placeholder = "https://… (необязательно)";
    const add = this.button("Добавить ответ", () => { void this.run(() => this.import()); });
    this.manual = this.el("details", "web-manual");
    this.answerFor = this.el("p", "settings-hint");
    this.manual.append(this.text("summary", "Вставить ответ вручную"), this.answerFor,
      this.field("Текст ответа", this.answer), this.field("Ссылка на диалог", this.link), add);
    this.actions = [this.submit, add];

    const work = this.el("div", "web-work");
    work.append(this.heading, this.head, this.chat, line, form, this.manual);
    const body = this.el("div", "web-body");
    body.append(this.history, work);
    root.append(tools, this.note, body);
    host.append(root);
    this.received = this.companion?.received ?? 0;
    this.unsubscribe = this.companion?.subscribe(() => { this.follow(); }) ?? (() => {});
    void this.run(() => this.start());
  }

  dispose(): void {
    this.disposed = true;
    this.unsubscribe();
  }

  private async start(): Promise<void> {
    await this.send("web.list", {});
    if (this.disposed || this.state === null) return;
    // Until 0.2.20 the choice lived in this browser only; the daemon needs it for agents.
    for (const site of this.state.providers) {
      const key = `aconsole.web.send.${site.id}`;
      const chosen = localStorage.getItem(key);
      if (chosen === null) continue;
      localStorage.removeItem(key);
      if ((chosen === "true") !== site.auto) {
        await this.send("web.configure", { provider_id: site.id, auto: chosen === "true" });
      }
    }
    this.options(this.provider, this.state.providers.map((item) => [item.id, item.title]));
    const draft = this.draft();
    if (draft !== null) this.provider.value = draft.provider;
    if (this.provider.selectedIndex < 0) this.provider.selectedIndex = 0;
    this.modes(draft?.mode);
    this.input.value = draft?.text ?? "";
    this.companion?.hello(this.state.companion?.version);
    const latest = this.own ? currentDialog(this.tasksHere())?.task_id : this.tasksHere()[0]?.task_id;
    const wanted = draft === null ? latest : draft.task;
    const exists = (id: string | null | undefined): boolean => this.tasksHere().some((item) => item.task_id === id);
    // A Web session has one conversation: a new one is another session.
    const chosen = exists(wanted) ? wanted ?? null : this.own ? latest ?? null : null;
    await this.choose(chosen);
    // The site chosen for the next question survives a rebuild too.
    if (draft !== null && chosen !== null && chosen === draft.task && this.site(draft.provider) !== undefined) {
      this.provider.value = draft.provider;
      this.modes(draft.mode);
      this.keepDraft();
      this.render();
    }
  }

  /** One command at a time; its failure is shown and nothing typed is lost. */
  private async run(act: () => Promise<unknown>): Promise<void> {
    for (const button of this.actions) button.disabled = true;
    this.say("");
    try {
      const done = await act();
      this.say(typeof done === "string" ? done : "");
    } catch (error) {
      this.say(messageOf(error), true);
    } finally {
      for (const button of this.actions) button.disabled = false;
    }
  }

  private readonly asks: PendingAsks;

  private async send(method: Method, params: Readonly<Record<string, JsonValue>>): Promise<WebState> {
    const state = await this.client.request(method, params) as WebState;
    if (this.disposed) return state;
    // Only the list names the companion; other answers leave it as it was.
    this.state = { ...state, companion: state.companion ?? this.state?.companion };
    if (state.selected != null && state.selected === this.current) {
      this.messages = state.messages ?? [];
      this.earlier = state.earlier ?? [];
      this.questions = state.questions ?? [];
      this.calls = state.calls ?? [];
    }
    this.kit.update(state.skills, state.skills_folder ?? "");
    this.render();
    return state;
  }

  private async choose(id: string | null): Promise<void> {
    if (this.current !== id) {
      this.earlier = [];
      this.calls = [];
      this.answer.value = this.link.value = "";
      this.links = [];
      this.messages = [];
      this.questions = [];
    }
    this.current = id;
    const task = this.task();
    if (task !== undefined) {
      this.provider.value = task.provider_id;
      this.modes(task.mode_id);
    }
    if (id === null) this.search.value = "";
    this.remove.dataset.sure = "false";
    this.remove.textContent = "Удалить диалог";
    this.keepDraft();
    this.render();
    if (id !== null) await this.send("web.read", { task_id: id });
  }

  /** The question joins the queue of the conversation; the page with the companion sends it. */
  private async ask(): Promise<string> {
    const text = this.input.value;
    if (text.trim() === "") {
      this.input.focus();
      return "";
    }
    if (this.shelf.busy) throw new Error("Файл ещё добавляется: отправьте вопрос чуть позже.");
    const files = this.shelf.files;
    const more: AskParams = files.length === 0 ? {} : { files: files.map((file) => file.file_id) };
    const from = this.moving() ? this.current : null;
    const params: AskParams = this.current !== null && from === null ? { text, task_id: this.current, ...more } : {
      text, provider_id: this.provider.value, mode_id: this.mode.value,
      session_id: this.session,
      ...(from === null ? {} : { continues: from }), ...more,
    };
    const place = `${from === null ? "" : `${from}>${this.provider.value}|`}${files.map((file) => `${file.file_id}|`).join("")}`;
    // A lost answer is asked again with the same request: the daemon queues it once. The
    // text is the key: after a reconnect the list may already show the dialog it created.
    const state = await this.asks.send(`web.ask|${this.session}|${place}${text}`, params,
      (sent) => this.send("web.ask", sent));
    if (state === null) return "Вопрос уже отправляется.";
    // Only the text that went is cleared: a person may have typed more meanwhile.
    if (this.input.value === text) this.input.value = "";
    this.shelf.sent(files);
    this.current = state.selected ?? null;
    this.calls = state.calls ?? [];
    this.earlier = state.earlier ?? [];
    this.messages = state.messages ?? [];
    this.questions = state.questions ?? [];
    this.keepDraft();
    this.render();
    if (this.companion !== null && this.companion.version !== null && !this.companion.outdated) {
      void this.companion.deliver();
      return "";
    }
    const done = await this.byHand();
    return files.length === 0 || done === "" ? done : `${done} Файлы приложите на сайте сами.`;
  }

  /** Without the companion a person sends: the text goes to the clipboard and the site opens. */
  private async byHand(): Promise<string> {
    const task = this.task();
    const head = this.headQuestion();
    if (task === undefined || head === undefined) return "";
    // Fixed before the first await: a person may switch the conversation meanwhile.
    const taskId = task.task_id;
    const questionId = head.question_id;
    let prompt = task.prompt;
    if (head.state === "queued" || head.state === "preparing") {
      const state = await this.send("web.resolve",
        { task_id: taskId, question_id: questionId, action: "send_manually" });
      const fresh = state.tasks.find((item) => item.task_id === taskId);
      if (fresh === undefined || (fresh.head_question ?? questionId) !== questionId) {
        throw new Error("В этом диалоге уже другой вопрос. Откройте диалог и отправьте актуальный.");
      }
      prompt = fresh.prompt;
    }
    try {
      await navigator.clipboard.writeText(prompt);
    } catch {
      throw new Error("Браузер не дал скопировать вопрос. Разрешите доступ к буферу обмена и нажмите ещё раз.");
    }
    await this.send("web.open", { task_id: taskId });
    return "Вопрос скопирован, сайт открыт. Вставьте его там, а ответ добавьте ниже.";
  }

  private async resolve(action: string): Promise<string> {
    const task = this.task();
    const head = this.headQuestion();
    if (task === undefined || head === undefined) return "";
    if (action === "open") {
      if (this.companion?.canReveal(task.task_id, head.question_id)) {
        this.companion?.reveal(task.task_id, head.question_id);
        return "";
      }
      await this.send("web.open", { task_id: task.task_id });
      return "";
    }
    if (action === "send_manually" && head.state === "needs_user") return this.byHand();
    await this.send("web.resolve", { task_id: task.task_id, question_id: head.question_id, action });
    if (action === "resume_preparation") void this.companion?.deliver();
    return "";
  }

  private headQuestion(): WebQuestionView | undefined {
    const task = this.task();
    return this.questions.find((item) => item.question_id === task?.head_question);
  }

  /** Other modes are switched on at the site, so the first question waits for a person. */
  private usual(task: WebTaskView | undefined): boolean {
    const known = this.moving() ? this.taken() : task;
    if (known !== undefined && known.session_url !== "") return true;
    return this.site(this.siteId())?.modes[0]?.id === this.mode.value;
  }

  /** The next question goes to another site, or to another mode, with this conversation. */
  private moving(): boolean {
    const task = this.task();
    return task !== undefined && !this.ofConcept(task) &&
      (task.provider_id !== this.provider.value || task.mode_id !== this.mode.value);
  }

  /** The dialog of a Web session that the chosen site already has. */
  private taken(): WebTaskView | undefined {
    return !this.own ? undefined : this.tasksHere().find((item) => !item.closed && item.session_url !== ""
      && item.provider_id === this.provider.value && item.mode_id === this.mode.value);
  }

  private ofConcept(task: WebTaskView): boolean {
    return task.origin_session?.startsWith("concept:") === true;
  }

  /** The companion has news; a saved answer is read from the project. */
  private follow(): void {
    this.render();
    const received = this.companion?.received ?? 0;
    if (received === this.received) return;
    this.received = received;
    void (this.current === null ? this.send("web.list", {}).then(() => this.join())
      : this.send("web.read", { task_id: this.current })).catch((error: unknown) => {
      this.say(messageOf(error), true);
    });
  }

  /** Another window has begun the conversation of this Web session. */
  private async join(): Promise<void> {
    const begun = this.own ? currentDialog(this.tasksHere()) : undefined;
    if (begun !== undefined && this.current === null && !this.disposed) await this.choose(begun.task_id);
  }

  private tasksHere(): readonly WebTaskView[] {
    return (this.state?.tasks ?? []).filter((item) => item.session_id === this.session ||
      (!this.own && item.origin_session?.startsWith("concept:") === true));
  }

  private guide(state: WebState): void {
    const version = this.companion?.version ?? null;
    const ready = state.companion ?? null;
    this.install.hidden = this.companion === null || (ready === null && version === null);
    const outdated = this.companion?.outdated === true;
    const key = `${version}|${ready?.version}|${outdated}`;
    if (this.install.dataset.key === key) return;
    this.install.dataset.key = key;
    const fresh = ready === null || version === ready.version;
    const title = version === null ? "Расширение для вставки и возврата ответа: не подключено"
      : outdated ? "Расширение устарело: вопросы отправляются вручную"
        : fresh ? "Расширение подключено" : "Расширение подключено, есть обновление";
    const body: HTMLElement[] = [];
    if (version !== null && outdated) {
      body.push(this.text("p", "Откройте chrome://extensions и нажмите «Обновить» у AConsole, затем перезагрузите эту страницу.",
        "settings-hint"));
    } else if (version !== null) {
      body.push(this.text("p", fresh ? "Текст вставляется на сайт сам, ответ возвращается сюда."
        : "Обновится само, когда вы закроете вкладки сайтов и перезагрузите эту страницу.", "settings-hint"));
    } else if (ready !== null) {
      const steps = this.el("ol");
      for (const step of ["Откройте AConsole в браузере с вашими аккаунтами: кнопка есть ниже.",
        "В новой вкладке введите chrome://extensions и включите «Режим разработчика».",
        "Нажмите «Загрузить распакованное расширение». Папка скрытая: в окне выбора нажмите Ctrl+L и вставьте путь."]) {
        steps.append(this.text("li", step));
      }
      const folder = this.el("input");
      folder.readOnly = true;
      folder.value = ready.folder;
      folder.addEventListener("focus", () => { folder.select(); });
      body.push(this.text("p", "Ставится один раз. Доступ только к сайтам из списка ниже и к этой странице AConsole.",
        "settings-hint"), steps,
        this.field("Папка расширения", folder), this.button("Скопировать путь", () => {
          void this.run(async () => {
            folder.select();
            await navigator.clipboard.writeText(folder.value);
            return "Путь скопирован.";
          });
        }));
    }
    this.install.dataset.status = version === null ? "missing" : outdated || !fresh ? "update" : "ready";
    const summary = this.el("summary");
    const status = this.text("span", title, "web-connection");
    if (version === null) {
      const cut = title.indexOf(":");
      status.replaceChildren(this.doc.createTextNode("Расширение"),
        this.text("span", title.slice("Расширение".length, cut + 1), "sr-only"),
        this.doc.createTextNode(title.slice(cut + 1)));
    }
    summary.append(status);
    this.install.replaceChildren(summary, ...body);
  }

  private async import(): Promise<string> {
    const task = this.task();
    if (task === undefined) return "";
    const params = {
      task_id: task.task_id, question_id: this.headQuestion()?.question_id ?? "", text: this.answer.value,
      session_url: this.link.value.trim(),
      sources: this.links.slice(0, 1000).map((item) => ({ url: item.url, title: item.title ?? "" })),
    };
    if (tooLarge(params)) {
      throw new Error("Ответ слишком большой для вставки: предел около 240 КБ. Добавьте его частями.");
    }
    await this.send("web.import", params);
    this.answer.value = this.link.value = "";
    this.links = [];
    return "Ответ добавлен в диалог.";
  }

  private async keep(message: WebMessageView): Promise<string> {
    const task = this.task();
    if (task === undefined) return "";
    await this.send("web.keep", { task_id: task.task_id, message_id: message.message_id });
    return `Сохранено в «Concepts»: «${task.title} · ${this.site(task.provider_id)?.title ?? ""}».`;
  }

  private askRemove(): void {
    const task = this.task();
    if (task === undefined) return;
    if (this.remove.dataset.sure !== "true") {
      this.remove.dataset.sure = "true";
      this.remove.textContent = "Точно удалить?";
      return;
    }
    void this.run(async () => {
      await this.send("web.delete", { task_id: task.task_id });
      await this.choose(null);
      return "Диалог удалён. Концепты из него и диалог на сайте остались.";
    });
  }

  private drawHistory(): void {
    const state = this.state;
    if (state === null) return;
    const tasks = this.tasksHere();
    // A Web session shows its list when there is a choice of a site.
    this.history.hidden = tasks.length < (this.own ? 2 : 1);
    this.search.hidden = tasks.length < 6 && !this.search.value;
    const needle = this.search.value.trim().toLocaleLowerCase("ru");
    const shown = !needle ? tasks : tasks.filter((item) => {
      const site = this.site(item.provider_id)?.title ?? item.provider_id;
      return `${item.title} ${site}`.toLocaleLowerCase("ru").includes(needle);
    });
    this.count.textContent = shown.length.toLocaleString("ru");
    this.empty.hidden = shown.length > 0;
    this.tasks.replaceChildren(...shown.map((item) => {
      const row = this.el("li");
      const button = this.button("", () => { void this.run(() => this.choose(item.task_id)); });
      button.setAttribute("aria-pressed", String(item.task_id === this.current));
      const progress = webProgress(item, this.companion);
      const status = progress || new Date(item.updated_at_ms).toLocaleString("ru",
        { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
      button.append(this.text("strong", item.title),
        this.text("small", `${this.site(item.provider_id)?.title ?? item.provider_id} · ${status}`));
      button.title = `${item.title} — ${status}`;
      if (progress) {
        button.dataset.activity = webNeedsPerson(item, this.companion) ? "action" : "pending";
      }
      row.append(button);
      return row;
    }));
  }

  private render(): void {
    const state = this.state;
    if (state === null || this.disposed) return;
    const task = this.task();
    const site = this.site(this.siteId());
    this.drawHistory();
    const moving = this.moving();
    const concept = task !== undefined && this.ofConcept(task);
    const agent = task !== undefined && Boolean(task.origin_session);
    this.heading.textContent = task?.title ?? "Новый вопрос";
    this.heading.title = this.heading.textContent;
    // The row of the session names the conversation already.
    this.heading.hidden = this.own && task !== undefined;
    this.heading.classList.toggle("is-new", task === undefined);
    this.sites.replaceChildren(...state.providers.map((item) => this.account(item, state)));
    this.guide(state);

    const connected = this.companion?.version != null;
    // The dialog of a concept stays with its concept and its tools.
    this.choices.hidden = concept;
    this.kit.root.hidden = this.shelf.button.hidden = concept || (agent && !moving);
    this.hint.hidden = task !== undefined && !moving;
    this.hint.textContent = [!moving ? "" : this.taken() !== undefined
      ? `${site?.title ?? "Сервис"} продолжит свой диалог и получит то, что пропустил.`
      : `${site?.title ?? "Сервис"} получит эту переписку вместе с вашим вопросом.`,
      site?.modes.find((item) => item.id === this.mode.value)?.hint ?? ""].filter(Boolean).join(" ");
    this.head.hidden = task === undefined;
    if (task !== undefined && this.head.dataset.task !== `${task.task_id}${task.session_url}`) {
      this.head.dataset.task = `${task.task_id}${task.session_url}`;
      const place = this.site(task.provider_id);
      const mode = place?.modes.find((item) => item.id === task.mode_id)?.title ?? task.mode_id;
      const open = this.el("a");
      open.href = task.session_url;
      open.target = "_blank";
      open.rel = "noopener noreferrer";
      open.textContent = "Открыть на сайте";
      open.hidden = task.session_url === "";
      this.head.replaceChildren(this.text("strong", `${place?.title ?? task.provider_id} · ${mode}`),
        open, this.remove);
    }
    this.conversation();
    this.live.textContent = task === undefined ? "" : webProgress(task, this.companion) || this.paused(task);
    this.decisions(task);
    this.input.placeholder = task === undefined ? "Что хотите узнать?" : moving ? `Следующий вопрос для ${site?.title ?? "другого сервиса"}` : "Продолжить диалог…";
    const usable = connected && this.companion?.outdated !== true;
    const automatic = usable && site?.auto && this.usual(task);
    this.submit.textContent = !usable ? "Скопировать и открыть сайт"
      : automatic ? `Отправить в ${site.title}` : "Подготовить вопрос";
    this.deliveryHint.textContent = !usable
      ? "Для фоновой работы подключите расширение. Вручную вопрос и ответ переносятся через буфер обмена."
      : automatic || !this.usual(task) ? "" : "Автоотправка выключена. Отправьте вопрос во вкладке сервиса.";
    this.submit.title = automatic ? "Enter — отправить, Shift+Enter — новая строка" : this.submit.textContent;
    this.autoRow.hidden = this.terms.hidden = !connected;
    this.autoSend.checked = (this.wanted?.site === site?.id ? this.wanted?.auto : undefined) ?? site?.auto ?? false;
    this.terms.textContent = [site?.terms ?? "", this.usual(task) ? ""
      : "Этот режим включается на сайте: первый вопрос отправьте там сами."].filter(Boolean).join(" ");
    this.manual.hidden = task === undefined;
    const head = this.headQuestion();
    this.answerFor.textContent = head === undefined ? "Ответ добавится к последнему вопросу."
      : `Ответ на вопрос: «${head.title}».`;
    if (state.obstacle && !connected && this.note.textContent === "") this.say(`${state.obstacle}.`, true);
  }

  /** After several turns of tools in a row the results wait for a person. */
  private paused(task: WebTaskView): string {
    const last = this.messages.at(-1);
    return (task.auto_steps ?? 0) >= 6 && this.calls.some((call) => call.answer_id === last?.message_id)
      ? "Модель шесть раз подряд запросила данные. Напишите «продолжай» или уточните вопрос: результаты уйдут вместе с ним." : "";
  }

  /** Redrawn only when it has changed: a person may be reading or copying it. */
  private conversation(): void {
    // One conversation, whatever sites it went through.
    const all = [...this.earlier, ...this.messages].sort((a, b) => a.created_at_ms - b.created_at_ms);
    const own = this.task()?.provider_id ?? this.siteId();
    const asked = new Map(this.questions.map((item) => [item.question_id, item]));
    const key = [this.current, this.calls.length, ...this.questions.map((item) => `${sentLine(item.sent ?? {})}${item.answer_tokens ?? 0}`),
      ...all.map((item) => `${item.message_id}:${item.text.length}:${(item.files ?? []).length}`)].join();
    if (key === this.drawn) return;
    this.drawn = key;
    this.chat.hidden = all.length === 0;
    this.chat.replaceChildren(...all.map((item, index) => {
      const box = this.el("article", "web-message");
      box.dataset.role = item.role;
      // Who answers is said where the conversation begins and where it moves to another site.
      const place = item.provider_id || own;
      if (this.earlier.length > 0 && (index === 0 || place !== (all[index - 1]?.provider_id || own))) {
        box.append(this.text("small", this.site(place)?.title ?? place, "web-place"));
      }
      const text = this.el("div", "web-message-text");
      const about = item.provider_id ? undefined : asked.get(item.role === "question" ? item.message_id : item.question_id ?? "");
      if (item.role === "question") {
        const service = item.text === RESULTS;
        box.dataset.service = String(service);
        text.textContent = service ? "Результаты переданы модели" : item.text;
        box.append(text);
        if ((item.files ?? []).length > 0) box.append(fileChips(this.doc, item.files ?? []));
        const sent = sentLine(about?.sent ?? {});
        if (sent) box.append(this.text("small", sent, "web-tokens"));
        return box;
      }
      const calls = this.calls.filter((call) => call.answer_id === item.message_id);
      renderSafeMarkdown(calls.length > 0 ? withoutCalls(item.text) : item.text, text);
      if (calls.length > 0) text.append(callList(this.doc, calls));
      const tools = this.el("div", "web-message-tools");
      tools.append(this.button("Скопировать", () => {
        void this.run(async () => { await navigator.clipboard.writeText(item.text); return "Ответ скопирован."; });
      }));
      if (!item.provider_id) {
        tools.append(this.button("Сохранить как концепт", () => { void this.run(() => this.keep(item)); }));
      }
      if (about?.answer_tokens) tools.append(this.text("small", estimated(about.answer_tokens), "web-tokens"));
      box.append(text);
      if ((item.files ?? []).length > 0) {
        box.append(receivedFiles(this.doc, item.files ?? [], (file, path) => this.saveFile(file, path)));
      }
      box.append(tools);
      return box;
    }));
    // Show the beginning of a new answer under its question.
    const last = this.chat.querySelector<HTMLElement>(".web-message[data-role='question']:nth-last-child(-n+2)")
      ?? this.chat.lastElementChild as HTMLElement | null;
    if (last) this.chat.scrollTop = last.offsetTop - this.chat.offsetTop;
  }

  private async saveFile(file: string, path: string): Promise<string> {
    const saved = await this.client.request("web.saveFile", { file_id: file, path }) as WebSavedFile;
    return `Сохранено в проект: ${saved.path}`;
  }

  /** Buttons for the head question; rebuilt only when it changes, so a click is never lost. */
  private decisions(task: WebTaskView | undefined): void {
    const head = this.headQuestion();
    const canReveal = !!(task && head && this.companion?.canReveal(task.task_id, head.question_id));
    const key = task && head
      ? `${task.task_id}:${head.question_id}:${head.state}:${head.granted}:${canReveal}:${task.waiting ?? 0}` : "";
    if (this.fixes.dataset.key === key) return;
    this.fixes.dataset.key = key;
    const list = (FIXES[head?.state ?? ""] ?? [])
      .filter(([action]) => !(head?.granted && action === "resume_preparation"));
    this.fixes.replaceChildren(...list.map(([action, label]) => {
      const shown = action === "close_dialog" && task !== undefined
        ? `${label} (вопросов: ${1 + (task.waiting ?? 0)})` : label;
      return this.button(shown, () => { void this.run(() => this.resolve(action)); });
    }));
    if (canReveal && task && head && !list.some(([action]) => action === "open")) {
      this.fixes.prepend(this.button("Показать вкладку", () => {
        this.companion?.reveal(task.task_id, head.question_id);
      }));
    }
  }

  private account(provider: WebProviderView, state: WebState): HTMLElement {
    const row = this.el("li");
    const open = this.button("Открыть", () => {
      void this.run(() => this.send("web.open", { provider_id: provider.id }));
    });
    open.setAttribute("aria-label", `Открыть ${provider.title}`);
    open.disabled = state.obstacle !== "";
    row.append(this.text("strong", provider.title), open);
    for (const mode of provider.modes) {
      const select = this.el("select");
      this.options(select, [["", modeNote({ ...mode, available: null })], ["yes", "работает"], ["no", "недоступен"]]);
      select.value = mode.available === null ? "" : mode.available ? "yes" : "no";
      if (mode.checked_at_ms !== null) {
        select.title = `Отмечено ${new Date(mode.checked_at_ms).toLocaleDateString("ru")}`;
      }
      select.addEventListener("change", () => {
        void this.run(async () => {
          await this.send("web.verify", {
            provider_id: provider.id, mode_id: mode.id,
            available: select.value === "" ? null : select.value === "yes",
          });
          this.modes(this.mode.value);
        });
      });
      const label = this.field(mode.title, select);
      select.setAttribute("aria-label", `${provider.title}: ${mode.title}`);
      row.append(label);
    }
    return row;
  }

  private modes(chosen?: string): void {
    const modes = this.site(this.provider.value)?.modes ?? [];
    this.options(this.mode, modes.map((item) => [item.id, `${item.title} — ${modeNote(item)}`]));
    const usable = modes.find((item) => item.available !== false) ?? modes[0];
    this.mode.value = modes.some((item) => item.id === chosen) ? chosen ?? "" : usable?.id ?? "";
  }

  private keepDraft(): void {
    const draft: Draft = {
      task: this.current, provider: this.provider.value, mode: this.mode.value,
      text: this.input.value,
    };
    sessionStorage.setItem(this.key, JSON.stringify(draft));
  }

  private draft(): Draft | null {
    try {
      return JSON.parse(sessionStorage.getItem(this.key) ?? "null") as Draft | null;
    } catch {
      return null;
    }
  }

  private task(): WebTaskView | undefined {
    return this.state?.tasks.find((item) => item.task_id === this.current);
  }

  /** The site that gets the next question. */
  private siteId(): string {
    const task = this.task();
    return task !== undefined && this.ofConcept(task) ? task.provider_id : this.provider.value;
  }

  private site(id: string): WebProviderView | undefined {
    return this.state?.providers.find((item) => item.id === id);
  }

  private say(text: string, failed = false): void {
    this.note.textContent = text;
    this.note.dataset.failed = String(failed);
  }

  private options(select: HTMLSelectElement, values: readonly (readonly [string, string])[]): void {
    select.replaceChildren(...values.map(([value, label]) => {
      const option = this.text("option", label);
      option.value = value;
      return option;
    }));
  }

  private field(label: string, control: HTMLElement): HTMLElement {
    const row = this.el("label", "web-field");
    // Without it the options of a list become a part of its name.
    control.setAttribute("aria-label", label);
    row.append(this.text("span", label), control);
    return row;
  }

  private button(label: string, act: () => void): HTMLButtonElement {
    const button = this.text("button", label);
    button.type = "button";
    button.addEventListener("click", act);
    return button;
  }

  private text<K extends keyof HTMLElementTagNameMap>(tag: K, text: string, className?: string): HTMLElementTagNameMap[K] {
    const node = this.el(tag, className);
    node.textContent = text;
    return node;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className?: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}
