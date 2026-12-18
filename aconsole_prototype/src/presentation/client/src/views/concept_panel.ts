import { settingsLink } from "../ui/glass";
import { pendingAsks, type AskParams, type PendingAsks } from "../store/pending_asks";
import type { ConceptCallView, ConceptState } from "../contracts/concept";
import type { WebMessageView } from "../contracts/web";
import { detailsOf, messageOf } from "../store/project_state_follower";
import type { JsonValue, WsClient } from "../transport/ws_client";
import { lineDiff, parsed, planLines, sectionOf } from "./concept_proposal";
import { renderSafeMarkdown } from "./concept_view";

type Method = "concept.read" | "concept.save" | "concept.delete" | "concept.configure" |
  "concept.ask" | "concept.decide" | "concept.restore";

const RESULTS = "Результаты инструментов AConsole";
type Shown = Required<ConceptState>;
const TEMPLATE = "## Цель\n\n## Контекст\n\n## Решение\n\n## Риски и вопросы\n";
const CALL_STATES: Readonly<Record<string, string>> = {
  pending: "ждёт решения", applied: "применено", rejected: "отклонено", done: "выполнено",
  failed: "ошибка", conflict: "концепция изменилась", stale: "устарело",
};
const BLOCKED: Readonly<Record<string, string>> = {
  processing: "AConsole обрабатывает ответ модели: следующий вопрос уйдёт после этого.",
  decisions: "Модель ждёт ваших решений по предложениям ниже: следующий вопрос уйдёт после них.",
};
const TOOL_NAMES: Readonly<Record<string, string>> = {
  concept_write: "Новая версия концепции", concept_section: "Раздел концепции",
  plan_draft: "Черновик плана",
};

/**
 * Project → Concepts: a concept, its revisions, and a web model that works on it.
 *
 * The model asks AConsole for data with tool calls in its answers. Reads run by
 * themselves; a change of the concept or a plan waits here for a person.
 */
export class ConceptPanel {
  private readonly doc: Document;
  private readonly note: HTMLElement;
  private readonly empty: HTMLElement;
  private readonly list: HTMLElement;
  private readonly head: HTMLElement;
  private readonly body: HTMLElement;
  private readonly sources: HTMLElement;
  private readonly editor: HTMLFormElement;
  private readonly titleInput: HTMLInputElement;
  private readonly textInput: HTMLTextAreaElement;
  private readonly model: HTMLElement;
  private readonly dialogs: HTMLSelectElement;
  private readonly site: HTMLSelectElement;
  private readonly chat: HTMLElement;
  private readonly calls: HTMLElement;
  private readonly input: HTMLTextAreaElement;
  private readonly stopNotices: () => void;
  private state: Shown | null = null;
  private editing: "new" | "edit" | null = null;
  /** The revision the editor was opened on: a save over a newer one is a conflict. */
  private base = 0;
  private readonly conflict: HTMLElement;
  private readonly hold: HTMLElement;
  private drawn = "";
  private disposed = false;
  private reload: ReturnType<typeof setTimeout> | null = null;

  /**
   * ``openPlan`` shows the Plan tab of the current session of this panel's own
   * project, never of another pane; false when no session is open there.
   */
  constructor(
    host: HTMLElement, private readonly client: WsClient,
    private readonly openPlan: () => boolean = () => false,
  ) {
    this.asks = pendingAsks(client);
    this.doc = host.ownerDocument;
    const root = this.el("div", "concept-work");
    this.note = this.el("p", "web-note");
    this.note.setAttribute("role", "status");
    this.empty = this.text("p", "Концепций пока нет. Создайте первую или сохраните ответ из панели Web.",
      "settings-hint");
    const aside = this.el("div", "web-list");
    this.list = this.el("ul");
    aside.append(this.button("+ Новая концепция", () => { this.edit("new"); }), this.list);

    this.head = this.el("div", "concept-head");
    this.body = this.el("article", "concept-doc");
    this.sources = this.el("ul", "concept-sources");
    this.editor = this.el("form", "concept-editor");
    this.titleInput = this.el("input");
    this.titleInput.setAttribute("aria-label", "Название");
    this.titleInput.placeholder = "Название концепции";
    this.textInput = this.el("textarea");
    this.textInput.rows = 18;
    this.textInput.setAttribute("aria-label", "Текст концепции");
    const save = this.text("button", "Сохранить", "web-primary");
    save.type = "submit";
    this.conflict = this.el("div", "concept-conflict");
    this.conflict.setAttribute("role", "alert");
    this.editor.append(this.conflict, this.titleInput, this.textInput, save,
      this.button("Отмена", () => { this.editing = null; this.render(); }));
    this.editor.addEventListener("submit", (event) => { event.preventDefault(); void this.run(() => this.save()); });

    this.model = this.el("section", "concept-model");
    this.dialogs = this.el("select");
    this.dialogs.setAttribute("aria-label", "Диалог с моделью");
    this.dialogs.addEventListener("change", () => {
      const value = this.dialogs.value;
      void this.run(() => this.send("concept.read", value === ""
        ? { slug: this.slug(), new_dialog: true } : { slug: this.slug(), dialog: value }));
    });
    this.site = this.el("select");
    this.site.setAttribute("aria-label", "Сайт");
    this.chat = this.el("div", "web-chat");
    this.chat.setAttribute("role", "log");
    this.calls = this.el("div", "concept-calls");
    const form = this.el("form", "web-form");
    this.input = this.el("textarea");
    this.input.rows = 3;
    this.input.setAttribute("aria-label", "Задача для модели");
    this.input.placeholder = "Что сделать с концепцией? Enter — отправить, Shift+Enter — новая строка";
    this.input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      form.requestSubmit();
    });
    const submit = this.text("button", "Отправить модели", "web-primary");
    submit.type = "submit";
    this.hold = this.el("p", "settings-hint");
    form.append(this.input, submit, this.hold);
    form.addEventListener("submit", (event) => { event.preventDefault(); void this.run(() => this.ask()); });
    const choose = this.el("div", "web-choices");
    choose.append(this.dialogs, this.site);
    this.model.append(this.text("h4", "Работа с моделью"), this.text("p",
      "Модель на сайте читает концепцию и проект через инструменты AConsole. Изменения " +
      "концепции и план вы применяете здесь. Нужна страница AConsole с расширением и " +
      "включённая автоматическая отправка для сайта.", "settings-hint"),
    choose, this.chat, this.calls, form);

    const main = this.el("div", "web-work");
    main.append(this.empty, this.head, this.body, this.sources, this.editor, this.model);
    const layout = this.el("div", "web-body");
    layout.append(aside, main);
    root.append(this.note, layout);
    host.append(root);
    this.stopNotices = client.onNotice((method) => {
      if (method !== "web.changed" || this.state?.selected == null) return;
      if (this.reload !== null) clearTimeout(this.reload);
      this.reload = setTimeout(() => { this.reload = null; void this.refresh(); }, 300);
    });
    void this.run(() => this.send("concept.read", {}));
  }

  shown(): void {
    void this.refresh();
  }

  dispose(): void {
    this.disposed = true;
    this.stopNotices();
    if (this.reload !== null) clearTimeout(this.reload);
  }

  private async refresh(): Promise<void> {
    if (this.editing !== null) return;
    const state = this.state;
    await this.run(() => this.send("concept.read", {
      slug: state?.selected ?? "", ...(state?.new_dialog ? { new_dialog: true } : { dialog: state?.dialog ?? "" }),
      revision: state && state.revision !== state.current ? state.revision : 0 }));
  }

  private slug(): string {
    return this.state?.selected ?? "";
  }

  private readonly asks: PendingAsks;

  private async send(method: Method, params: Readonly<Record<string, JsonValue>>): Promise<void> {
    const state = await this.client.request(method, params) as ConceptState;
    if (this.disposed) return;
    this.state = {
      selected: null, title: "", markdown: "", revision: 0, current: 0, files: false, sources: [],
      dialogs: [], dialog: null, messages: [], calls: [], title_inferred: false, new_dialog: false, blocked: "",
      ...state,
    };
    this.render();
  }

  private async run(act: () => Promise<unknown>): Promise<void> {
    this.say("");
    try {
      const done = await act();
      this.say(typeof done === "string" ? done : "");
    } catch (error) {
      this.say(messageOf(error), true);
    }
  }

  private edit(mode: "new" | "edit"): void {
    this.editing = mode;
    this.titleInput.value = mode === "new" ? "" : this.state?.title ?? "";
    this.textInput.value = mode === "new" ? TEMPLATE : this.state?.markdown ?? "";
    this.base = mode === "new" ? 0 : this.state?.revision ?? 0;
    this.conflict.replaceChildren();
    this.render();
    this.titleInput.focus();
  }

  private async save(): Promise<string> {
    const state = this.state;
    const fresh = this.editing === "new";
    try {
      await this.send("concept.save", {
        title: this.titleInput.value, markdown: this.textInput.value,
        slug: fresh ? "" : state?.selected ?? "", revision: fresh ? 0 : this.base,
      });
    } catch (error) {
      const current = Number(detailsOf(error)["current_revision"] ?? 0);
      if (fresh || current === 0) throw error;
      await this.clash(current);
      return "";
    }
    this.editing = null;
    this.conflict.replaceChildren();
    this.render();
    return fresh ? "Концепция создана." : "Сохранена новая ревизия.";
  }

  /** Somebody saved meanwhile: the text typed stays in the editor, the newer one is shown. */
  private async clash(current: number): Promise<void> {
    const mine = this.textInput.value;
    const slug = this.slug();
    const theirs = await this.client.request("concept.read", { slug, revision: current }) as ConceptState;
    const fold = this.el("details");
    const diff = this.el("pre", "concept-diff");
    for (const line of lineDiff(theirs.markdown ?? "", mine)) {
      const row = this.text("span", `${line.kind === "gone" ? "−" : line.kind === "new" ? "+" : " "} ${line.text}\n`);
      row.dataset.kind = line.kind;
      diff.append(row);
    }
    fold.append(this.text("summary", `Сравнить с ревизией ${current}`), diff);
    this.conflict.replaceChildren(
      this.text("p", `Пока вы правили, сохранена ревизия ${current}. Ваш текст остался в редакторе.`),
      fold,
      this.button(`Сохранить мой текст поверх ревизии ${current}`, () => {
        this.base = current;
        void this.run(() => this.save());
      }));
  }

  private async ask(): Promise<string> {
    const text = this.input.value.trim();
    if (!text) return "";
    const fresh = this.dialogs.value === "";
    const params: AskParams = fresh
      ? { slug: this.slug(), text, provider_id: this.site.value }
      : { slug: this.slug(), text, dialog: this.dialogs.value };
    const queued = await this.asks.send(`concept.ask|${this.slug()}|${text}`, params,
      (sent) => this.send("concept.ask", sent).then(() => true));
    if (queued === null) return "Вопрос уже отправляется.";
    if (this.input.value.trim() === text) this.input.value = "";
    return "Вопрос в очереди. Ответ появится здесь, когда сайт закончит.";
  }

  private render(): void {
    const state = this.state;
    if (state === null || this.disposed) return;
    this.list.replaceChildren(...state.concepts.map((item) => {
      const row = this.el("li");
      const open = this.button("", () => {
        this.editing = null;
        void this.run(() => this.send("concept.read", { slug: item.slug }));
      });
      open.setAttribute("aria-pressed", String(item.slug === state.selected));
      open.append(this.text("strong", item.title), this.text("small", `ревизия ${item.revision}`));
      row.append(open);
      return row;
    }));
    const chosen = state.selected ?? null;
    this.editor.hidden = this.editing === null;
    this.head.hidden = this.body.hidden = this.model.hidden = this.sources.hidden =
      chosen === null || this.editing !== null;
    this.empty.hidden = chosen !== null || this.editing !== null;
    if (chosen === null) return;
    this.renderHead(state);
    renderSafeMarkdown(state.markdown, this.body);
    this.sources.replaceChildren(...state.sources.filter((item) => /^https?:\/\//.test(item.url)).map((item) => {
      const row = this.el("li");
      const link = this.text("a", item.title || item.url);
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      row.append(link);
      return row;
    }));
    if (state.sources.length === 0) this.sources.hidden = true;
    const dialogs = state.dialogs.map((item): [string, string] => [item.task_id,
      `${state.providers.find((site) => site.id === item.provider_id)?.title ?? item.provider_id} · ${item.title}`]);
    this.options(this.dialogs, [...dialogs, ["", "Новый диалог…"]], state.new_dialog ? "" : state.dialog ?? "");
    this.options(this.site, state.providers.map((site): [string, string] =>
      [site.id, site.auto ? site.title : `${site.title} (нет автоматической отправки)`]),
    this.site.value || (state.providers.find((site) => site.auto)?.id ?? ""));
    this.site.hidden = this.dialogs.value !== "";
    this.conversation(state.messages);
    this.hold.textContent = BLOCKED[state.blocked] ?? state.blocked;
    this.hold.hidden = state.blocked === "";
    this.calls.replaceChildren(...state.calls.filter((call) => TOOL_NAMES[call.tool] !== undefined)
      .map((call) => this.call(call)));
  }

  private renderHead(state: Shown): void {
    const revisions = this.el("select");
    revisions.setAttribute("aria-label", "Ревизия");
    this.options(revisions, Array.from({ length: state.current }, (_, index): [string, string] => {
      const number = state.current - index;
      return [String(number), number === state.current ? `ревизия ${number} (текущая)` : `ревизия ${number}`];
    }), String(state.revision));
    revisions.addEventListener("change", () => {
      void this.run(() => this.send("concept.read", { slug: this.slug(), revision: Number(revisions.value) }));
    });
    const files = this.el("input");
    files.type = "checkbox";
    files.checked = state.files;
    files.addEventListener("change", () => {
      void this.run(() => this.send("concept.configure", { slug: this.slug(), files: files.checked }));
    });
    const filesRow = this.el("label", "web-auto");
    filesRow.append(files, this.text("span", "Модель может читать файлы проекта (их текст уйдёт на сайт)"));
    const remove = this.button("Удалить", () => {
      if (!window.confirm(`Удалить концепцию «${state.title}» и её диалоги?`)) return;
      void this.run(() => this.send("concept.delete", { slug: this.slug() }));
    });
    const old = state.revision !== state.current;
    const title = this.text("h3", state.title);
    if (state.title_inferred) title.title = "У этой ревизии не сохранено название: показано текущее.";
    const restore = this.button(`Восстановить ревизию ${state.revision}`, () => {
      void this.run(async () => {
        await this.send("concept.restore", { slug: this.slug(), revision: state.revision, head: state.current });
        return "Восстановлено новой ревизией.";
      });
    });
    restore.hidden = !old;
    const edit = this.button("Редактировать", () => { this.edit("edit"); });
    edit.hidden = old;
    this.head.replaceChildren(title, revisions, edit, restore, remove, filesRow,
      settingsLink(this.head.ownerDocument, "concepts", "Доступ"));
    if (state.title_inferred) this.head.append(this.text("small", "название не сохранено в ревизии", "settings-hint"));
  }

  /** Redrawn only when it has changed: a person may be reading or copying it. */
  private conversation(messages: readonly WebMessageView[]): void {
    const key = [this.state?.dialog, ...messages.map((item) => `${item.message_id}:${item.text.length}`)].join();
    if (key === this.drawn) return;
    this.drawn = key;
    this.chat.hidden = messages.length === 0;
    this.chat.replaceChildren(...messages.map((item) => {
      const box = this.el("article", "web-message");
      box.dataset.role = item.role;
      const text = this.el("div", "web-message-text");
      if (item.role === "answer") renderSafeMarkdown(item.text, text);
      else if (item.text.startsWith(RESULTS)) {
        const fold = this.el("details");
        fold.append(this.text("summary", "Результаты инструментов отправлены модели"), this.text("pre", item.text));
        text.append(fold);
      } else text.textContent = item.text;
      box.append(text);
      return box;
    }));
    this.chat.scrollTop = this.chat.scrollHeight;
  }

  private call(call: ConceptCallView): HTMLElement {
    const box = this.el("article", "concept-call");
    box.dataset.state = call.state;
    const current = this.state?.current ?? 0;
    const base = call.base_revision ?? 0;
    box.append(this.text("strong", `${TOOL_NAMES[call.tool] ?? call.tool} · ${CALL_STATES[call.state] ?? call.state}`),
      this.text("small", base ? ` к ревизии ${base}` : "", "settings-hint"));
    if (call.state === "pending" && base && base !== current) {
      box.append(this.text("p", `Концепция изменилась после предложения: сейчас ревизия ${current}.`, "settings-hint"));
    }
    box.append(this.proposal(call));
    if (call.result) box.append(this.text("p", call.result, "settings-hint"));
    if (call.state === "pending") {
      const apply = this.button("Применить", () => {
        void this.run(() => this.send("concept.decide", { call_id: call.call_id, apply: true }));
      });
      apply.className = "web-primary";
      box.append(apply, this.button("Отклонить", () => {
        void this.run(() => this.send("concept.decide", { call_id: call.call_id, apply: false }));
      }));
    }
    if (call.state === "conflict" || call.state === "stale") {
      box.append(this.button("Запросить заново", () => {
        void this.run(async () => {
          const params = { slug: this.slug(), dialog: call.task_id,
            text: `Предложение ${call.tool} было сделано для ревизии ${base || "?"}, а текущая — ${current}. ` +
              "Прочитай текущую ревизию и повтори предложение для неё." };
          const queued = await this.asks.send(`concept.ask|${JSON.stringify(params)}`, params,
            (sent) => this.send("concept.ask", sent).then(() => true));
          return queued === null ? "Вопрос уже отправляется."
            : "Вопрос в очереди: модель попросили повторить предложение.";
        });
      }));
    }
    if (call.tool === "plan_draft" && call.state === "applied") {
      box.append(this.button("Открыть черновик", () => {
        if (!this.openPlan()) {
          this.say("Черновик во вкладке «План» сессии: откройте сессию проекта.", true);
        }
      }));
    }
    return box;
  }

  /** What would change: lines of the text against the base, or the steps of a plan. */
  private proposal(call: ConceptCallView): HTMLElement {
    const args = parsed(call.args);
    if (call.tool === "plan_draft") return this.text("pre", planLines(args).join("\n"));
    const markdown = typeof args["markdown"] === "string" ? args["markdown"] : "";
    const heading = typeof args["heading"] === "string" ? args["heading"] : "";
    const state = this.state;
    if (state === null || call.state !== "pending" || state.revision !== state.current) {
      return this.text("pre", heading ? `## ${heading}\n\n${markdown}` : markdown || call.args);
    }
    const before = call.tool === "concept_section" ? sectionOf(state.markdown, heading) : state.markdown;
    const fold = this.el("details");
    fold.open = true;
    const diff = this.el("pre", "concept-diff");
    for (const line of lineDiff(before, markdown)) {
      const row = this.text("span", `${line.kind === "gone" ? "−" : line.kind === "new" ? "+" : " "} ${line.text}\n`);
      row.dataset.kind = line.kind;
      diff.append(row);
    }
    fold.append(this.text("summary", heading ? `Раздел «${heading}»: что изменится` : "Что изменится"), diff);
    return fold;
  }

  private options(select: HTMLSelectElement, items: readonly (readonly [string, string])[], value: string): void {
    select.replaceChildren(...items.map(([id, label]) => {
      const option = this.el("option");
      option.value = id;
      option.textContent = label;
      return option;
    }));
    select.value = value;
  }

  private say(text: string, error = false): void {
    this.note.textContent = text;
    this.note.dataset.failed = String(error);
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
