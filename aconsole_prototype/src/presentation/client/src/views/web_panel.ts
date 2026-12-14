import type {
  WebModeView, WebProviderView, WebSaveParams, WebSource, WebState, WebTaskView,
} from "../contracts/web";
import { messageOf } from "../store/project_state_follower";
import type { JsonValue, WsClient } from "../transport/ws_client";

/** One command is one WebSocket message of at most 256 KiB, its envelope included. */
const MAX_COMMAND_BYTES = 250_000;
const STATES: Readonly<Record<string, string>> = {
  draft: "черновик", sent: "ждёт ответа", imported: "ответ сохранён",
};

interface Form {
  readonly task: string | null;
  readonly provider: string;
  readonly mode: string;
  readonly skill: string;
  readonly title: string;
  readonly goal: string;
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

/** Project → Web: prepare a task, hand it to a site, keep the answer as a concept. */
export class WebPanel {
  private readonly doc: Document;
  private readonly note: HTMLElement;
  private readonly sites: HTMLElement;
  private readonly tasks: HTMLElement;
  private readonly provider: HTMLSelectElement;
  private readonly mode: HTMLSelectElement;
  private readonly skill: HTMLSelectElement;
  private readonly title: HTMLInputElement;
  private readonly goal: HTMLTextAreaElement;
  private readonly hint: HTMLElement;
  private readonly preview: HTMLDetailsElement;
  private readonly prompt: HTMLTextAreaElement;
  private readonly answerBox: HTMLElement;
  private readonly saved: HTMLElement;
  private readonly link: HTMLInputElement;
  private readonly answer: HTMLTextAreaElement;
  private readonly remove: HTMLButtonElement;
  private readonly actions: readonly HTMLButtonElement[];
  private readonly key: string;
  private links: WebSource[] = [];
  private state: WebState | null = null;
  private current: string | null = null;
  private disposed = false;

  constructor(host: HTMLElement, private readonly client: WsClient, project: string) {
    this.doc = host.ownerDocument;
    this.key = `aconsole.web.${project}`;
    const root = this.el("div", "web-panel");
    this.note = this.el("p", "web-note");
    this.note.setAttribute("role", "status");
    const accounts = this.el("details", "web-sites");
    this.sites = this.el("ul");
    accounts.append(this.text("summary", "Сайты и режимы в ваших аккаунтах"),
      this.text("p", "Сайты открываются вкладками в отдельном профиле браузера: войдите один раз, " +
        "входы сохранятся. Отметьте, какие режимы действительно есть.", "settings-hint"),
      this.button("Открыть AConsole в этом браузере", () => { void this.run(() =>
        this.send("web.open", {})); }), this.sites);

    const list = this.el("div", "web-list");
    this.tasks = this.el("ul");
    list.append(this.button("+ Новая задача", () => { this.choose(null); this.goal.focus(); }), this.tasks);

    const form = this.el("form", "web-form");
    form.addEventListener("submit", (event) => { event.preventDefault(); });
    this.provider = this.el("select");
    this.mode = this.el("select");
    this.skill = this.el("select");
    this.title = this.el("input");
    this.title.maxLength = 200;
    this.title.placeholder = "По первым словам задачи";
    this.goal = this.el("textarea");
    this.goal.rows = 6;
    this.goal.placeholder = "Что нужно узнать или сделать и что важно учесть";
    this.hint = this.el("p", "settings-hint");
    this.provider.addEventListener("change", () => { this.modes(); });
    this.mode.addEventListener("change", () => { this.showHint(); });
    form.addEventListener("input", () => { this.keep(); });
    form.addEventListener("change", () => { this.keep(); });
    const save = this.button("Сохранить", () => { void this.run(() => this.save()); });
    const go = this.button("Скопировать и открыть сайт", () => { void this.run(() => this.hand()); });
    go.className = "web-primary";
    this.remove = this.button("Удалить", () => { this.askRemove(); });
    const buttons = this.el("div", "extension-actions");
    buttons.append(go, save, this.remove);
    this.prompt = this.el("textarea");
    this.prompt.readOnly = true;
    this.prompt.rows = 10;
    this.prompt.setAttribute("aria-label", "Текст для отправки");
    this.preview = this.el("details");
    this.preview.append(this.text("summary", "Текст, который будет отправлен"), this.prompt);
    const choices = this.el("div", "web-choices");
    choices.append(this.field("Сайт", this.provider), this.field("Режим", this.mode),
      this.field("Скилл", this.skill));
    form.append(choices, this.hint, this.field("Название", this.title),
      this.field("Задача", this.goal), buttons, this.preview);

    this.answerBox = this.el("section", "web-answer");
    this.saved = this.el("p", "settings-hint");
    this.answer = this.el("textarea");
    this.answer.rows = 8;
    this.answer.placeholder = "Вставьте сюда скопированный ответ или отчёт";
    this.answer.addEventListener("paste", (event) => {
      this.links.push(...linksOf(event.clipboardData?.getData("text/html") ?? ""));
    });
    this.link = this.el("input");
    this.link.type = "url";
    this.link.placeholder = "https://… (необязательно)";
    const keepAnswer = this.button("Сохранить ответ в проект", () => {
      void this.run(() => this.import());
    });
    this.answerBox.append(this.text("h3", "Ответ"), this.saved, this.field("Текст ответа", this.answer),
      this.field("Ссылка на диалог", this.link), keepAnswer);
    this.actions = [save, go, keepAnswer];

    const work = this.el("div", "web-work");
    work.append(form, this.answerBox);
    const body = this.el("div", "web-body");
    body.append(list, work);
    root.append(accounts, this.note, body);
    host.append(root);
    void this.run(() => this.send("web.list", {}));
  }

  dispose(): void {
    this.disposed = true;
  }

  /** One command at a time; its failure is shown and nothing typed is lost. */
  private async run(act: () => Promise<string | void>): Promise<void> {
    for (const button of this.actions) button.disabled = true;
    this.say("");
    try {
      this.say(await act() ?? "");
    } catch (error) {
      this.say(messageOf(error), true);
    } finally {
      for (const button of this.actions) button.disabled = false;
    }
  }

  private async send(
    method: "web.list" | "web.save" | "web.open" | "web.import" | "web.verify" | "web.delete",
    params: Readonly<Record<string, JsonValue>>,
  ): Promise<void> {
    const state = await this.client.request(method, params) as WebState;
    if (this.disposed) return;
    const first = this.state === null;
    this.state = state;
    if (first) {
      const draft = this.kept();
      this.options(this.provider, state.providers.map((item) => [item.id, item.title]));
      this.options(this.skill, [["", "Без скилла"],
        ...state.skills.map((item): [string, string] => [item.id, item.title])]);
      this.choose(draft?.task ?? null, draft);
    }
    this.render();
  }

  private async save(): Promise<string> {
    const params: WebSaveParams = {
      provider_id: this.provider.value, mode_id: this.mode.value, skill_id: this.skill.value,
      title: this.title.value, goal: this.goal.value, task_id: this.current,
    };
    await this.send("web.save", { ...params });
    sessionStorage.removeItem(this.key);
    this.choose(this.state?.selected ?? null);
    return "Задача сохранена.";
  }

  /** The text is copied before the browser takes the focus from this page. */
  private async hand(): Promise<string> {
    if (this.changed()) await this.save();
    const task = this.task();
    if (task === undefined) return "";
    try {
      await navigator.clipboard.writeText(task.prompt);
    } catch {
      this.preview.open = true;
      this.prompt.select();
      throw new Error("Браузер не дал скопировать текст. Он выделен ниже: скопируйте его сами.");
    }
    await this.send("web.open", { task_id: task.task_id });
    return "Текст скопирован, сайт открыт. Вставьте текст, выберите режим и отправьте. " +
      "Если сайт недоступен или лимит исчерпан, задача останется здесь.";
  }

  private async import(): Promise<string> {
    const task = this.task();
    if (task === undefined) return "";
    const text = this.answer.value;
    const params = {
      task_id: task.task_id, text, session_url: this.link.value.trim(),
      sources: this.links.slice(0, 1000).map((item) => ({ url: item.url, title: item.title ?? "" })),
    };
    if (new TextEncoder().encode(JSON.stringify(params)).length > MAX_COMMAND_BYTES) {
      throw new Error("Ответ слишком большой для вставки: предел около 240 КБ. Сохраните его частями.");
    }
    await this.send("web.import", params);
    this.clearAnswer();
    this.choose(task.task_id);
    return "Ответ сохранён в проект. Он доступен в панели «Concepts».";
  }

  private clearAnswer(): void {
    this.answer.value = "";
    this.link.value = "";
    this.links = [];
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
      sessionStorage.removeItem(this.key);
      this.choose(null);
      return "Задача удалена. Сохранённые ответы остались в «Concepts».";
    });
  }

  private choose(id: string | null, draft: Form | null = null): void {
    const task = this.state?.tasks.find((item) => item.task_id === id);
    if (this.current !== (task?.task_id ?? null)) this.clearAnswer();
    this.current = task?.task_id ?? null;
    this.provider.value = draft?.provider ?? task?.provider_id ?? (this.provider.value || "gemini");
    if (this.provider.selectedIndex < 0) this.provider.selectedIndex = 0;
    this.modes(draft?.mode ?? task?.mode_id);
    this.skill.value = draft?.skill ?? task?.skill_id ?? "";
    if (this.skill.selectedIndex < 0) this.skill.selectedIndex = 0;
    this.title.value = draft?.title ?? task?.title ?? "";
    this.goal.value = draft?.goal ?? task?.goal ?? "";
    if (this.link.value === "") this.link.value = task?.session_url ?? "";
    this.remove.dataset.sure = "false";
    this.remove.textContent = "Удалить";
    if (draft === null) sessionStorage.removeItem(this.key);
    this.render();
  }

  private render(): void {
    const state = this.state;
    if (state === null) return;
    const task = this.task();
    this.tasks.replaceChildren(...state.tasks.map((item) => {
      const row = this.el("li");
      const button = this.button("", () => { this.choose(item.task_id); });
      button.setAttribute("aria-pressed", String(item.task_id === this.current));
      button.append(this.text("strong", item.title),
        this.text("small", `${this.site(item.provider_id)?.title ?? item.provider_id} · ` +
          (STATES[item.state] ?? item.state)));
      row.append(button);
      return row;
    }));
    this.sites.replaceChildren(...state.providers.map((item) => this.account(item, state)));
    this.remove.hidden = task === undefined;
    this.preview.hidden = task === undefined;
    this.prompt.value = task?.prompt ?? "";
    this.answerBox.hidden = task === undefined;
    this.saved.textContent = task && task.revision > 0
      ? `Сохранено ответов: ${task.revision}. Новый текст станет следующей ревизией.`
      : "Скопируйте ответ на сайте и вставьте сюда. Ссылки из текста сохранятся как источники.";
    if (state.obstacle && this.note.textContent === "") this.say(`${state.obstacle}.`, true);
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
    this.showHint();
  }

  private showHint(): void {
    this.hint.textContent = this.site(this.provider.value)?.modes
      .find((item) => item.id === this.mode.value)?.hint ?? "";
  }

  private changed(): boolean {
    const task = this.task();
    return task === undefined || task.provider_id !== this.provider.value ||
      task.mode_id !== this.mode.value || task.skill_id !== this.skill.value ||
      task.title !== this.title.value.trim() || task.goal !== this.goal.value.trim();
  }

  /** Another session rebuilds the panel; what was typed comes back with it. */
  private keep(): void {
    const form: Form = {
      task: this.current, provider: this.provider.value, mode: this.mode.value,
      skill: this.skill.value, title: this.title.value, goal: this.goal.value,
    };
    sessionStorage.setItem(this.key, JSON.stringify(form));
  }

  private kept(): Form | null {
    try {
      return JSON.parse(sessionStorage.getItem(this.key) ?? "null") as Form | null;
    } catch {
      return null;
    }
  }

  private task(): WebTaskView | undefined {
    return this.state?.tasks.find((item) => item.task_id === this.current);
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
