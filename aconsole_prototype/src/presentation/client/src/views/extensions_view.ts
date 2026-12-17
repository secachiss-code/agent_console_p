import type {
  CheckView, ExtensionList, ExtensionView, SettingView,
} from "../contracts/analysis_command";
import { messageOf } from "../store/project_state_follower";
import type { JsonValue, WsClient } from "../transport/ws_client";

const BUSY_POLL_MS = 700;
const KINDS: Readonly<Record<string, string>> = {
  lint: "Линтинг", security: "Безопасность", profile: "Профилирование",
};
const OPERATIONS: Readonly<Record<string, string>> = {
  install: "Устанавливается…", update: "Обновляется…", uninstall: "Удаляется…",
};
type Value = string | number | boolean;

/** Settings → Extensions: the catalog, the installed packages and the project's checks. */
export class ExtensionsView {
  private readonly doc: Document;
  private readonly search: HTMLInputElement;
  private readonly language: HTMLSelectElement;
  private readonly kind: HTMLSelectElement;
  private readonly tabs: readonly [HTMLButtonElement, HTMLButtonElement];
  private readonly refresh: HTMLButtonElement;
  private readonly scope: HTMLElement;
  private readonly note: HTMLElement;
  private readonly cards: HTMLElement;
  private readonly errors = new Map<string, string>();
  /** Typed values not saved yet: an answer to another change redraws the cards. */
  private readonly drafts = new Map<string, Value>();
  private readonly opened = new Set<string>();
  private list: ExtensionList | null = null;
  private installed = false;
  private asked = false;
  /** A shared package waits here until a person has seen which projects use it. */
  private confirming: { readonly id: string; readonly method: string } | null = null;
  private request = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;

  /** ``focus`` names the extension whose card is shown once the list arrives. */
  constructor(
    host: HTMLElement, private readonly client: WsClient, private readonly project = "",
    private focus: string | null = null,
  ) {
    this.doc = host.ownerDocument;
    const bar = this.el("div", "index-tabs");
    this.tabs = [this.button("Каталог", () => { this.select(false); }),
      this.button("Установленные", () => { this.select(true); })];
    this.refresh = this.button("Обновить каталог", () => { void this.update("extension.refresh"); });
    bar.append(...this.tabs, this.refresh);
    const tools = this.el("div", "extension-filters");
    this.search = this.el("input");
    this.search.type = "search";
    this.search.placeholder = "Поиск";
    this.search.setAttribute("aria-label", "Поиск расширений");
    this.search.addEventListener("input", () => { this.render(); });
    this.language = this.filter("Язык");
    this.kind = this.filter("Тип проверки");
    tools.append(this.search, this.language, this.kind);
    this.note = this.el("p", "settings-hint");
    this.note.setAttribute("role", "status");
    this.cards = this.el("ul", "extension-cards");
    this.scope = this.el("p", "settings-hint");
    host.append(bar, tools, this.scope, this.note, this.cards);
    void this.update("extension.list");
  }

  dispose(): void {
    this.request += 1;
    if (this.timer !== null) clearTimeout(this.timer);
  }

  /** Bring the asked card into view once; without it the catalog stays with a note. */
  private reveal(): void {
    const wanted = this.focus;
    if (wanted === null) return;
    this.focus = null;
    const card = this.cards.querySelector<HTMLElement>(
      `.extension-card[data-extension="${CSS.escape(wanted)}"]`);
    if (card === null) {
      this.note.textContent = `Расширения ${wanted} нет в каталоге. ${this.note.textContent ?? ""}`;
      return;
    }
    card.tabIndex = -1;
    card.scrollIntoView({ block: "nearest" });
    (card.querySelector<HTMLElement>("button:not([disabled])") ?? card).focus();
  }

  private select(installed: boolean): void {
    this.installed = installed;
    this.render();
  }

  private async update(
    method: "extension.list" | "extension.refresh" | "extension.install" |
      "extension.uninstall" | "extension.configure",
    params: Readonly<Record<string, JsonValue>> = {},
  ): Promise<void> {
    const request = ++this.request;
    const ident = typeof params["extension_id"] === "string" ? params["extension_id"] : null;
    if (method === "extension.refresh") {
      this.asked = true;
      this.refresh.disabled = true;
      this.note.textContent = "Загружается каталог…";
    }
    let failure = "";
    try {
      const list = await this.client.request(method, params) as ExtensionList;
      if (request !== this.request) return;
      this.list = list;
      if (ident !== null) this.errors.delete(ident);
      if (method === "extension.configure") {
        const saved = params["settings"] as Readonly<Record<string, JsonValue>>;
        for (const [name, value] of Object.entries(saved)) {
          const key = `${ident}:${String(params["check_id"])}:${name}`;
          if (this.drafts.get(key) === value) this.drafts.delete(key);
        }
      }
    } catch (error) {
      if (request !== this.request) return;
      failure = messageOf(error);
      if (ident !== null) this.errors.set(ident, failure);
    } finally {
      this.refresh.disabled = false;
    }
    this.render(ident === null ? failure : "");
    if (this.list !== null) this.reveal();
    if (this.list?.catalog_configured && this.list.catalog_received_at_ms === null && !this.asked) {
      void this.update("extension.refresh");
      return;
    }
    if (this.timer !== null) clearTimeout(this.timer);
    if (this.list?.extensions.some((item) => item.operation !== "")) {
      this.timer = setTimeout(() => { void this.update("extension.list"); }, BUSY_POLL_MS);
    }
  }

  private render(failure = ""): void {
    this.tabs[0].setAttribute("aria-pressed", String(!this.installed));
    this.tabs[1].setAttribute("aria-pressed", String(this.installed));
    const list = this.list;
    if (list === null) {
      this.note.textContent = failure || "Загрузка…";
      return;
    }
    this.refresh.hidden = !list.catalog_configured || list.catalog_bundled === true;
    this.scope.textContent = `Пакет ставится один раз и его версия общая для всех проектов. ` +
      `Включение проверок и их параметры${this.project ? ` здесь относятся к проекту «${this.project}»` : " у каждого проекта свои"}.`;
    this.note.textContent = [failure, this.catalogText(list, failure !== ""),
      list.obstacle && `Расширения нельзя запустить на этом компьютере: ${list.obstacle}. ` +
        "Индекс кода продолжает работать."].filter(Boolean).join(" ");
    this.options(this.language, "Любой язык", list.extensions.flatMap((item) => item.languages));
    this.options(this.kind, "Любая проверка",
      list.extensions.flatMap((item) => item.checks.map((check) => check.kind)), KINDS);
    const words = this.search.value.trim().toLowerCase();
    const shown = list.extensions.filter((item) =>
      (this.installed ? item.installed_version !== null : true) &&
      (!this.language.value || item.languages.includes(this.language.value)) &&
      (!this.kind.value || item.checks.some((check) => check.kind === this.kind.value)) &&
      [item.title, item.publisher, item.description, item.extension_id]
        .join(" ").toLowerCase().includes(words));
    const active = this.doc.activeElement;
    const key = active instanceof HTMLElement && this.cards.contains(active)
      ? active.dataset.key : undefined;
    this.cards.replaceChildren(...shown.map((item) => this.card(item, list)));
    if (key) this.cards.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
    if (shown.length === 0) {
      this.cards.append(this.text("li", this.installed && !words
        ? "Расширения ещё не установлены." : "Ничего не найдено.", "settings-hint"));
    }
  }

  private catalogText(list: ExtensionList, failed: boolean): string {
    if (list.catalog_bundled) {
      return list.catalog_received_at_ms === null
        ? "Пакеты расширений отсутствуют в сборке. Пересоберите или переустановите AConsole."
        : "Расширения из поставки AConsole доступны для установки без сети.";
    }
    if (!list.catalog_configured) {
      return "Каталог расширений не настроен в этой поставке. Установленные расширения работают.";
    }
    if (list.catalog_received_at_ms === null) return "Каталог ещё не загружен.";
    const when = new Date(list.catalog_received_at_ms).toLocaleString("ru");
    return failed ? `Показан сохранённый список от ${when}.` : `Каталог получен ${when}.`;
  }

  private card(item: ExtensionView, list: ExtensionList): HTMLElement {
    const card = this.el("li", "extension-card");
    card.dataset.extension = item.extension_id;
    const head = this.el("div", "extension-head");
    const versions = item.installed_version === null
      ? [item.available_version ?? ""]
      : [`установлена ${item.installed_version}`,
        item.available_version !== null && item.available_version !== item.installed_version
          ? `доступна ${item.available_version}` : ""];
    head.append(this.text("strong", item.title),
      this.text("span", [item.publisher, ...versions].filter(Boolean).join(" · ")));
    card.append(head, this.text("p", item.description, "settings-hint"),
      this.text("p", item.checks.map((check) =>
        `${check.title} (${KINDS[check.kind] ?? check.kind})`).join(", ")));
    const actions = this.el("div", "extension-actions");
    const act = (label: string, method: "extension.install" | "extension.uninstall"): void => {
      const button = this.button(label, () => {
        if (item.installed_version !== null && item.projects.length > 0) {
          this.confirming = { id: item.extension_id, method };
          this.render();
          this.cards.querySelector<HTMLElement>(".extension-confirm button")?.focus();
          return;
        }
        void this.update(method, { extension_id: item.extension_id });
      });
      button.dataset.key = `${item.extension_id}:${method}`;
      button.setAttribute("aria-label", `${label}: ${item.title}`);
      button.disabled = item.operation !== "";
      actions.append(button);
    };
    const error = this.errors.get(item.extension_id) ?? item.error;
    if (item.installed_version === null) {
      if (item.available_version === null) {
        actions.append(this.text("span", `Нет версии для этой системы (${list.platform}).`));
      } else act(error ? "Повторить установку" : "Установить", "extension.install");
    } else {
      if (item.update_available) {
        act(error ? "Повторить обновление" : `Обновить до ${item.available_version}`, "extension.install");
      }
      act("Удалить", "extension.uninstall");
    }
    if (item.operation) actions.append(this.text("span", OPERATIONS[item.operation] ?? item.operation));
    card.append(actions);
    if (this.confirming?.id === item.extension_id && item.operation === "") {
      card.append(this.confirmation(item, this.confirming.method));
    }
    if (error) {
      const line = this.text("p", error, "extension-error");
      line.setAttribute("role", "alert");
      card.append(line);
    }
    if (item.installed_version !== null) {
      card.append(...item.checks.map((check) => this.check(item, check)));
    }
    card.append(this.details(item));
    return card;
  }

  private confirmation(item: ExtensionView, method: string): HTMLElement {
    const box = this.el("div", "extension-confirm");
    const remove = method === "extension.uninstall";
    const done = (): void => { this.confirming = null; this.render(); };
    const go = this.button(remove ? "Удалить пакет" : "Обновить пакет", () => {
      this.confirming = null;
      void this.update(remove ? "extension.uninstall" : "extension.install",
        { extension_id: item.extension_id });
    });
    const stay = this.button("Отмена", done);
    box.append(this.text("p", `Проверки этого пакета включены в проектах: ${item.projects.join(", ")}. ` +
      (remove ? "После удаления они перестанут выполняться." : "После обновления они выполнятся заново.")),
      stay, go);
    return box;
  }

  private check(item: ExtensionView, check: CheckView): HTMLElement {
    const set = this.el("fieldset", "settings-group");
    set.append(this.text("legend", check.title));
    const values: Record<string, Value> = Object.fromEntries(
      check.settings.map((field) => [field.name,
        this.drafts.get(`${item.extension_id}:${check.check_id}:${field.name}`) ?? field.value]));
    const save = (enabled: boolean): void => {
      void this.update("extension.configure", {
        extension_id: item.extension_id, check_id: check.check_id, enabled, settings: values,
      });
    };
    const row = this.el("label", "settings-check");
    const box = this.el("input");
    box.type = "checkbox";
    box.checked = check.enabled;
    box.dataset.key = `${item.extension_id}:${check.check_id}`;
    box.addEventListener("change", () => { save(box.checked); });
    row.append(box, this.text("span", this.project ? `Включить для текущего проекта (${this.project})` : "Включить для текущего проекта"));
    if (check.trigger === "manual") row.append(this.text("small", "Запускается вручную в диагностике"));
    set.append(...check.settings.map((field) => this.setting(item, check, { ...field, value: values[field.name] ?? field.value }, (value) => {
      values[field.name] = value;
      if (box.checked) save(true);
    })), row);
    return set;
  }

  private setting(
    item: ExtensionView, check: CheckView, field: SettingView, change: (value: Value) => void,
  ): HTMLElement {
    const row = this.el("label", "settings-field");
    let control: HTMLInputElement | HTMLSelectElement;
    if (field.type === "choice") {
      const select = this.el("select");
      select.append(...field.choices.map((name) => this.text("option", name)));
      select.value = String(field.value);
      control = select;
    } else {
      const input = this.el("input");
      input.type = field.type === "boolean" ? "checkbox" : field.type === "integer" ? "number" : "text";
      if (field.type === "boolean") input.checked = field.value === true;
      else input.value = String(field.value);
      control = input;
    }
    const key = `${item.extension_id}:${check.check_id}:${field.name}`;
    const read = (): Value => field.type === "boolean" ? (control as HTMLInputElement).checked
      : field.type === "integer" ? Number(control.value) : control.value;
    control.dataset.key = key;
    control.addEventListener("input", () => { this.drafts.set(key, read()); });
    control.addEventListener("change", () => { change(read()); });
    row.append(this.text("span", field.title + (field.required ? " *" : "")), control);
    return row;
  }

  private details(item: ExtensionView): HTMLElement {
    const details = this.el("details");
    details.open = this.opened.has(item.extension_id);
    details.addEventListener("toggle", () => {
      if (details.open) this.opened.add(item.extension_id);
      else this.opened.delete(item.extension_id);
    });
    const rows: [string, string][] = [
      ["Совместимость", item.platforms.join(", ")],
      ["Языки", item.languages.join(", ") || "любые"],
      ["Доступная версия", item.available_version ?? "нет"],
      ["Включено в проектах", item.projects.join(", ") || "нигде"],
      ...item.checks.map((check): [string, string] => [`Читает: ${check.title}`,
        [...check.files, ...check.inputs].join(", ")]),
      ["Доступ", "только копия этих файлов; без сети, домашнего каталога и других проектов"],
    ];
    const table = this.el("dl");
    for (const [name, value] of rows) table.append(this.text("dt", name), this.text("dd", value));
    details.append(this.text("summary", "Подробнее"), table);
    return details;
  }

  private filter(label: string): HTMLSelectElement {
    const select = this.el("select");
    select.setAttribute("aria-label", label);
    select.addEventListener("change", () => { this.render(); });
    return select;
  }

  private options(
    select: HTMLSelectElement, any: string, values: readonly string[],
    names: Readonly<Record<string, string>> = {},
  ): void {
    const kept = select.value;
    const sorted = ["", ...[...new Set(values)].sort()];
    if (sorted.length === select.options.length) return;
    select.replaceChildren(...sorted.map((value) => {
      const option = this.text("option", value === "" ? any : names[value] ?? value);
      option.value = value;
      return option;
    }));
    select.value = sorted.includes(kept) ? kept : "";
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
