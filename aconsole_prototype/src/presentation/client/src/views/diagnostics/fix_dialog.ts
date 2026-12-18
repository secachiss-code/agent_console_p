import type { FixChoice, FixQueue, FixTarget } from "../../contracts/finding_fix";
import type { FixModels, FixPreview, FixProfiles } from "../../contracts/fix_batch";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { settingsLink } from "../../ui/glass";
import { button, el } from "./dom";
import { findings } from "./labels";

const PREFS = "aconsole.fix.prefs";
const MODELS = "aconsole.fix.models";
const DEFAULT_MODEL = "";
const MANUAL = "\u0000manual";

export interface FixRequest {
  readonly title: string;
  readonly subtitle: string;
  readonly choice?: FixChoice;
  readonly findings?: readonly FixTarget[];
}

const METHODS: readonly (readonly [string, string, string])[] = [
  ["smart", "Автоисправление, затем агент при необходимости",
    "Сначала безопасная правка анализатора без токенов; где её нет — агент в отдельной сессии."],
  ["auto", "Только автоисправление анализатором", "Без модели и токенов; правило может не иметь безопасной правки."],
  ["model", "С помощью агента", "Каждое замечание — в новой чистой сессии выбранного CLI."],
];
const POLICIES: readonly (readonly [string, string])[] = [
  ["review_model", "Просмотр изменений агента (безопасные автоисправления — сразу)"],
  ["auto_single", "Применять однофайловые изменения после успешной проверки"],
  ["always_review", "Всегда показывать изменения перед применением"],
];
const MODEL_STATES: Readonly<Record<string, string>> = {
  ok: "", aliases: "CLI не сообщает список: доступны псевдонимы и точное имя модели.",
  empty: "CLI не вернул ни одной модели.", no_cli: "CLI не найден.",
  no_provider: "В CLI не подключён провайдер моделей.", unavailable: "Каталог временно недоступен.",
};

/**
 * One dialog for every start of a fix: the exact scope first, then the way,
 * the CLI and a model it really offers, and how changes reach the project.
 */
export class FixDialog {
  private readonly doc: Document;
  private readonly dialog: HTMLDialogElement;
  private request: FixRequest | null = null;
  private preview: FixPreview | null = null;
  private catalogRequest = 0;
  private profiles: FixProfiles["items"] = [];

  constructor(
    doc: Document, host: HTMLElement, private readonly client: WsClient,
    private readonly sessionId: string, private readonly started: (queue: FixQueue) => void,
  ) {
    this.doc = doc;
    this.dialog = el(doc, "dialog", "fix-dialog");
    this.dialog.setAttribute("aria-labelledby", "fix-dialog-title");
    host.append(this.dialog);
  }

  async open(request: FixRequest): Promise<void> {
    this.request = request;
    this.preview = null;
    const doc = this.doc;
    const prefs = this.prefs();
    const form = el(doc, "form", "fix-dialog-form");
    form.method = "dialog";
    const title = el(doc, "h3", "", request.title);
    title.id = "fix-dialog-title";
    const scope = el(doc, "p", "diag-muted", request.subtitle);
    const preview = el(doc, "p", "fix-preview", "Считаю точный объём…");
    preview.setAttribute("role", "status");
    const methods = el(doc, "fieldset", "fix-methods");
    methods.append(el(doc, "legend", "", "Способ"));
    for (const [value, label, hint] of METHODS) {
      const row = el(doc, "label", "fix-radio");
      const input = el(doc, "input");
      input.type = "radio";
      input.name = "method";
      input.value = value;
      input.checked = value === (prefs.method ?? "smart");
      row.append(input, el(doc, "span", "", label), el(doc, "small", "diag-muted", hint));
      methods.append(row);
    }
    const tool = this.field("Инструмент");
    const profile = el(doc, "select");
    profile.setAttribute("aria-label", "Инструмент");
    tool.append(profile);
    const modelField = this.field("Модель");
    const model = el(doc, "select");
    model.setAttribute("aria-label", "Модель");
    const manual = el(doc, "input");
    manual.placeholder = "Точный идентификатор модели";
    manual.setAttribute("aria-label", "Точный идентификатор модели");
    manual.hidden = true;
    const refresh = button(doc, "Обновить список", () => { void this.loadModels(profile.value, model, manual, modelNote, true); }, "diag-small");
    const modelNote = el(doc, "p", "diag-muted");
    modelNote.setAttribute("role", "status");
    modelField.append(model, manual, refresh, modelNote);
    const parallelField = this.field("Одновременно");
    const parallel = el(doc, "select");
    parallel.setAttribute("aria-label", "Сколько исправлений выполнять одновременно");
    parallel.append(...[1, 2, 3, 4, 6, 8].map((count) => this.option(String(count),
      count === 1 ? "1 — по очереди" : `до ${count} сразу`)));
    parallel.value = String(prefs.parallel ?? 3);
    parallelField.append(parallel, el(doc, "small", "diag-muted",
      "Каждое — в своей копии проекта и своей сессии CLI. Два исправления одного файла не идут одновременно. " +
      "Больше одновременных запусков — быстрее, но выше расход лимитов CLI."));
    const applyField = this.field("Применение");
    const apply = el(doc, "select");
    apply.setAttribute("aria-label", "Применение");
    apply.append(...POLICIES.map(([value, label]) => this.option(value, label)));
    apply.value = prefs.apply ?? "review_model";
    applyField.append(apply, el(doc, "small", "diag-muted",
      "Изменение нескольких файлов или удаление файла всегда ждёт решения. Перед записью сверяются хэши файлов."));
    const caching = el(doc, "p", "fix-caching");
    caching.append(doc.createTextNode("Кэширование: по настройкам проекта. Каждое замечание — новая чистая сессия CLI; "),
      settingsLink(doc, "cache", "Политика кэширования"));
    const error = el(doc, "p", "fix-error");
    error.setAttribute("role", "alert");
    const actions = el(doc, "div", "fix-dialog-actions");
    const cancel = button(doc, "Отмена", () => { this.dialog.close(); });
    const start = el(doc, "button", "diag-primary", "Начать исправление");
    start.type = "submit";
    start.disabled = true;
    actions.append(cancel, start);
    form.append(title, scope, preview, methods, tool, modelField, parallelField, applyField, caching,
      error, actions);
    this.dialog.replaceChildren(form);
    const method = (): string => (form.querySelector<HTMLInputElement>("input[name=method]:checked")?.value ?? "smart");
    const sync = (): void => {
      const auto = method() === "auto";
      tool.hidden = auto;
      modelField.hidden = auto;
      const autoRadio = form.querySelector<HTMLInputElement>("input[value=auto]");
      if (autoRadio && this.preview && !this.preview.auto) {
        autoRadio.disabled = true;
        autoRadio.parentElement?.setAttribute("title", "Выбранные проверки не исправляют сами");
        if (autoRadio.checked) form.querySelector<HTMLInputElement>("input[value=smart]")!.checked = true;
      }
      const needsAgent = method() === "model";
      start.disabled = !this.preview || this.preview.queueable === 0 || (needsAgent && !profile.value);
    };
    methods.addEventListener("change", sync);
    profile.addEventListener("change", () => {
      void this.loadModels(profile.value, model, manual, modelNote, false);
      sync();
    });
    model.addEventListener("change", () => { manual.hidden = model.value !== MANUAL; if (!manual.hidden) manual.focus(); });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const chosen = model.value === MANUAL ? manual.value.trim() : model.value;
      void this.start(method(), profile.value, chosen, apply.value, Number(parallel.value), error, start);
    });
    this.dialog.showModal();
    try {
      this.profiles = (await this.client.request("fix.profiles", {}) as FixProfiles).items;
    } catch (failure) {
      error.textContent = messageOf(failure);
    }
    profile.replaceChildren(this.option("", "Без агента — только автоисправление"),
      ...this.profiles.map((item) => {
        const option = this.option(item.profile_id, `${item.profile_id}${item.kind ? ` · ${item.kind}` : ""}` +
          (item.found ? "" : " · CLI не найден"));
        option.disabled = !item.found;
        return option;
      }));
    const known = this.profiles.find((item) => item.profile_id === prefs.profile && item.found);
    profile.value = known ? known.profile_id : "";
    void this.loadModels(profile.value, model, manual, modelNote, false);
    await this.loadPreview(preview);
    sync();
  }

  private async loadPreview(host: HTMLElement): Promise<void> {
    const request = this.request;
    if (request === null) return;
    try {
      const preview = await this.client.request("fix.preview", {
        session_id: this.sessionId, choice: (request.choice ?? null) as unknown as JsonValue,
        findings: (request.findings ?? []) as unknown as JsonValue,
      }) as FixPreview;
      if (this.request !== request) return;
      this.preview = preview;
      const parts = [`Будет поставлено: ${findings(preview.queueable)}`];
      if (preview.duplicates) parts.push(`уже в очереди: ${preview.duplicates}`);
      if (preview.over_limit) parts.push(`всего по фильтру ${preview.total}; за один запуск — не больше ${preview.limit}, остальное — следующей партией`);
      host.textContent = parts.join(" · ");
    } catch (error) {
      host.textContent = messageOf(error);
    }
  }

  private async loadModels(profile: string, select: HTMLSelectElement, manual: HTMLInputElement,
    note: HTMLElement, refresh: boolean): Promise<void> {
    const request = ++this.catalogRequest;
    const remembered = this.remembered(profile);
    select.replaceChildren(this.option(DEFAULT_MODEL, "По умолчанию CLI"));
    manual.hidden = true;
    if (!profile) {
      note.textContent = "";
      select.disabled = true;
      return;
    }
    select.disabled = false;
    note.textContent = "Загружаю модели…";
    let answer: FixModels;
    try {
      answer = await this.client.request("fix.models", { profile_id: profile, refresh }) as FixModels;
    } catch (error) {
      if (request === this.catalogRequest) note.textContent = messageOf(error);
      return;
    }
    if (request !== this.catalogRequest) return;  // The answer of an earlier profile.
    const byProvider = new Map<string, HTMLOptGroupElement>();
    for (const item of answer.items ?? []) {
      const provider = item.provider || "модели";
      let group = byProvider.get(provider);
      if (!group) {
        group = el(this.doc, "optgroup");
        group.label = provider;
        byProvider.set(provider, group);
        select.append(group);
      }
      group.append(this.option(item.model_id, `${item.title || item.model_id}${item.title && item.title !== item.model_id ? ` — ${item.model_id}` : ""}${item.default ? " (по умолчанию)" : ""}`));
    }
    select.append(this.option(MANUAL, "Ввести точный идентификатор…"));
    const ids = (answer.items ?? []).map((item) => item.model_id);
    if (remembered && ids.includes(remembered)) select.value = remembered;
    else if (remembered) {
      select.value = MANUAL;
      manual.hidden = false;
      manual.value = remembered;
    }
    const count = ids.length;
    note.textContent = [MODEL_STATES[answer.state] ?? answer.state, answer.reason ?? "",
      answer.state === "ok" ? `моделей: ${count}` : ""].filter(Boolean).join(" ");
  }

  private async start(method: string, profile: string, model: string, apply: string,
    parallel: number, error: HTMLElement, start: HTMLButtonElement): Promise<void> {
    const request = this.request;
    const preview = this.preview;
    if (request === null || preview === null) return;
    start.disabled = true;
    error.textContent = "";
    const requestId = this.doc.defaultView?.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
    try {
      const queue = await this.client.request("fix.start", {
        session_id: this.sessionId, choice: (request.choice ?? null) as unknown as JsonValue,
        findings: (request.findings ?? []) as unknown as JsonValue, method,
        profile_id: method === "auto" ? "" : profile, model: method === "auto" ? "" : model, apply,
        limit: Math.max(1, Math.min(preview.limit, preview.queueable + preview.duplicates)),
        request_id: requestId, title: "", parallel,
        expected: preview.queueable + preview.duplicates,
      }) as FixQueue;
      this.remember(method, profile, model, apply, parallel);
      this.dialog.close();
      this.started(queue);
    } catch (failure) {
      error.textContent = messageOf(failure);
      start.disabled = false;
      await this.loadPreview(this.dialog.querySelector(".fix-preview") ?? error);
    }
  }

  private prefs(): { method?: string; profile?: string; apply?: string; parallel?: number } {
    return this.read(PREFS) as { method?: string; profile?: string; apply?: string; parallel?: number };
  }

  private remembered(profile: string): string {
    const found = this.read(MODELS)[profile];
    return typeof found === "string" ? found : "";
  }

  private remember(method: string, profile: string, model: string, apply: string, parallel: number): void {
    try {
      const storage = this.doc.defaultView?.localStorage;
      storage?.setItem(PREFS, JSON.stringify({ method, profile, apply, parallel }));
      if (profile) storage?.setItem(MODELS, JSON.stringify({ ...this.read(MODELS), [profile]: model }));
    } catch { /* A private window keeps no choice. */ }
  }

  private read(key: string): Record<string, unknown> {
    try {
      const raw = this.doc.defaultView?.localStorage.getItem(key);
      const value: unknown = raw ? JSON.parse(raw) : {};
      return value !== null && typeof value === "object" ? value as Record<string, unknown> : {};
    } catch {
      return {};
    }
  }

  private field(label: string): HTMLElement {
    const box = el(this.doc, "div", "fix-field");
    box.append(el(this.doc, "span", "fix-field-label", label));
    return box;
  }

  private option(value: string, title: string): HTMLOptionElement {
    const option = el(this.doc, "option", "", title);
    option.value = value;
    return option;
  }
}
