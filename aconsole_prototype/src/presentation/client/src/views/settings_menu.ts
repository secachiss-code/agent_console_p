import type { WebState } from "../contracts/web";
import type { WsClient } from "../transport/ws_client";
import type { ConceptState } from "../contracts/concept";
import { segmented } from "../ui/glass";
import { iconButton } from "../ui/icons";
import { LEVEL_NAMES } from "./approval_panel";
import { appearanceView, syncAppearance } from "./appearance_settings";
import { setUiPrefs, transparencyReason, uiPrefs, watchUiPrefs, type UiPrefs } from "../store/ui_prefs";
import { CacheSettingsView } from "./cache_settings_view";
import { ExtensionsView } from "./extensions_view";
import { fixParallelSetting } from "./fix_parallel_setting";

interface ApprovalSettings {
  enabled: boolean;
  mode: string;
  timeout_s: number;
  on_timeout: string;
  auto_read: boolean;
  auto_edit: boolean;
  auto_safe_shell: boolean;
  agents: Record<string, boolean>;
  risk_threshold: string;
}

interface ApprovalRule {
  readonly id: string;
  readonly effect: string;
  readonly kind: string;
  readonly pattern: string;
  readonly agent: string;
  readonly scope: string;
}

interface LogEntry {
  readonly at_ms: number;
  readonly agent: string;
  readonly summary: string;
  readonly decision: string;
  readonly by: string;
  readonly reason: string;
  readonly level: string | null;
}

interface ApprovalConfig {
  readonly settings: ApprovalSettings;
  readonly rules: readonly ApprovalRule[];
  readonly log: readonly LogEntry[];
  readonly guards: readonly string[];
  readonly agents: readonly string[];
}

const AGENT_NAMES: Readonly<Record<string, string>> = {
  claude: "Claude Code", codex: "Codex", opencode: "OpenCode",
};
const MODES = [
  ["manual", "Спрашивать всё", "Каждый вопрос агента показывается карточкой. Правила могут только запрещать."],
  ["auto", "Спрашивать без правила", "Отвечают правила и готовые наборы, об остальном AConsole спросит."],
  ["autonomous", "Без присмотра: отклонять без правила", "Отвечают правила и готовые наборы, остальное отклоняется с причиной."],
  ["allow", "Всегда разрешать", "Вопросов нет: разрешается всё, включая секреты, настройки агентов и запись вне проекта. Останавливают только ваши правила Deny и Ask и встроенные запреты (sudo, rm -rf вне проекта, force push). Команды внутри $(…) и sh -c не проверяются."],
  ["deny", "Запрещать по умолчанию", "Без правила действие отклоняется без карточки. Правила Allow, Deny и Ask действуют."],
  ["risk", "По критичности", "Без правила разрешаются действия до выбранного порога, об остальных AConsole спросит."],
] as const;
const SECTIONS = [["appearance", "Внешний вид"], ["agents", "Агенты"], ["permissions", "Разрешения"],
  ["limits", "Лимиты"], ["extensions", "Расширения"], ["web", "Web"], ["concepts", "Концепции"],
  ["cache", "Кэширование"], ["log", "Журнал"]] as const;
/** Where each section acts: the person sees whose setting changes. */
const SCOPES: Readonly<Record<string, string>> = {
  appearance: "Приложение", agents: "Приложение", permissions: "Глобально, проект и сессия",
  limits: "Приложение", extensions: "Глобально и проект", web: "Глобально", concepts: "Концепция",
  cache: "Проект, профиль и модель", log: "Проект",
};

/** An open project the settings can switch to. */
export interface SettingsProject {
  readonly id: string;
  readonly label: string;
}

/** What the rest of the client lends to the settings. */
export interface SettingsOptions {
  /** Registered agent profiles and the agents found on this computer. */
  readonly profiles?: () => readonly string[];
  readonly detected?: () => readonly { readonly name: string; readonly executable: string }[];
  /** Opens the dialog that registers a profile. */
  readonly addProfile?: () => void;
  /** Puts the limit display form into ``host``. */
  readonly limits?: (host: HTMLElement) => void;
  /** The open projects of the window. */
  readonly projects?: () => readonly SettingsProject[];
}
const WEB_POLICIES = [
  ["session", "Правило на сессию",
    "Первый вопрос агента к веб-модели в сессии ждёт вашего решения в разрешениях. Разрешение действует до конца сессии."],
  ["free", "Без одобрения",
    "Агенты спрашивают сайты, на которых включена автоматическая отправка, без вопросов к вам."],
] as const;

function isConfig(raw: unknown): raw is ApprovalConfig {
  return typeof raw === "object" && raw !== null && "settings" in raw && "rules" in raw;
}

let menus = 0;

/** The Settings menu: a gear in the sidebar head that opens a sectioned dialog. */
export class SettingsMenu {
  private readonly doc: Document;
  private readonly dialog: HTMLDialogElement;
  private readonly body: HTMLElement;
  private readonly nav: HTMLElement;
  private readonly status: HTMLElement;
  /** Two projects on the screen must not share one radio group. */
  private readonly radio = `approval-mode-${++menus}`;
  private section: string = "appearance";
  /** Permissions show either the actions or the rules. */
  private permissions: "actions" | "rules" = "actions";
  private projects: readonly SettingsProject[] = [];
  private readonly picker: HTMLSelectElement;
  private config: ApprovalConfig | null = null;
  private extensions: ExtensionsView | null = null;
  private target: string | null = null;
  private back: (() => void) | null = null;
  private appearanceSnapshot: UiPrefs | null = null;
  private appearanceStale = false;
  private readonly appearanceChanged = new Set<keyof UiPrefs>();
  private unwatchAppearance: (() => void) | null = null;

  constructor(head: HTMLElement | null, root: HTMLElement, private readonly client: WsClient,
    private readonly project = "", private readonly session: () => string | undefined = () => undefined,
    private readonly projectId = "", private readonly options: SettingsOptions = {}) {
    this.doc = root.ownerDocument;
    if (head !== null) {
      const gear = iconButton(this.doc, "gear", "Настройки", "settings-gear");
      gear.addEventListener("click", () => { void this.open(); });
      head.append(gear);
    }

    this.dialog = this.el("dialog", "settings-dialog glass-dialog");
    this.dialog.setAttribute("aria-label", "Настройки");
    this.dialog.addEventListener("close", () => {
      this.extensions?.dispose();
      this.unwatchAppearance?.();
      this.unwatchAppearance = null;
      this.appearanceSnapshot = null;
      const back = this.back;
      this.back = null;
      back?.();
    });
    this.dialog.addEventListener("click", (event) => {
      if (event.target === this.dialog) this.dialog.close();
    });
    const title = this.el("header", "settings-head");
    const name = this.el("h2");
    name.textContent = project ? `Настройки · ${project}` : "Настройки";
    const close = this.el("button", "settings-close");
    close.type = "button";
    close.textContent = "✕";
    close.setAttribute("aria-label", "Закрыть настройки");
    close.addEventListener("click", () => { this.dialog.close(); });
    this.picker = this.el("select", "settings-project");
    this.picker.setAttribute("aria-label", "Проект настроек");
    this.picker.hidden = true;
    this.picker.addEventListener("change", () => {
      const id = this.picker.value;
      if (id === this.projectId) return;
      // Another project's settings live in its own pane: the window opens them there.
      this.dialog.dispatchEvent(new CustomEvent("aconsole:settings-project", {
        bubbles: true, detail: { project: id, section: this.section },
      }));
      this.dialog.close();
    });
    title.append(name, this.picker, close);
    this.nav = this.el("nav", "settings-nav");
    this.body = this.el("div", "settings-body");
    this.status = this.el("p", "settings-status");
    this.status.setAttribute("role", "status");
    const frame = this.el("div", "settings-frame");
    frame.append(this.nav, this.body);
    this.dialog.append(title, frame, this.status);
    root.append(this.dialog);
  }

  dispose(): void {
    this.unwatchAppearance?.();
    this.unwatchAppearance = null;
    this.dialog.remove();
  }

  /**
   * ``target`` opens the card of one extension; ``back`` runs when the dialog
   * closes, so the focus returns to the control that opened it.
   */
  async open(section?: string, target?: { readonly extension: string; readonly back: () => void },
    projects?: readonly SettingsProject[]): Promise<void> {
    if (section === "actions" || section === "rules") {
      this.permissions = section;
      this.section = "permissions";
    } else if (section) {
      this.section = section;
    }
    this.projects = projects ?? this.options.projects?.() ?? this.projects;
    this.picker.replaceChildren(...this.projects.map((item) => {
      const option = this.el("option");
      option.value = item.id;
      option.textContent = item.label;
      return option;
    }));
    this.picker.value = this.projectId;
    this.picker.hidden = this.projects.length < 2;
    this.target = target?.extension ?? null;
    this.back = target?.back ?? null;
    if (!this.dialog.open) {
      this.appearanceSnapshot = { ...uiPrefs() };
      this.appearanceStale = false;
      this.appearanceChanged.clear();
      this.dialog.showModal();
      this.unwatchAppearance = watchUiPrefs((prefs, reason) => {
        if (reason === "external") this.appearanceStale = true;
        if (this.section === "appearance") {
          syncAppearance(this.body, prefs);
          const reset = this.body.querySelector<HTMLButtonElement>("[data-action=restore-appearance]");
          if (reset) reset.disabled = this.appearanceStale;
        }
        if (reason === "external") this.say("Оформление изменено в другом окне");
        if (reason === "storage-error") this.say("Настройки действуют до закрытия окна");
        this.showTransparencyReason();
      });
    }
    await this.load();
  }

  private showTransparencyReason(): void {
    const reason = this.body.querySelector<HTMLElement>("[data-transparency-reason]");
    if (!reason) return;
    const text = uiPrefs().glass === "full" ? transparencyReason(this.doc.defaultView) : "";
    if (reason.textContent !== text) reason.textContent = text;
  }

  private async load(): Promise<void> {
    if (this.section === "appearance") {
      this.say("");
      this.render();
      return;
    }
    try {
      const raw = await this.client.request("approval.config", {});
      if (!isConfig(raw)) throw new Error("Invalid settings response");
      this.config = raw;
      this.say("");
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось загрузить настройки");
    }
    this.render();
  }

  private render(): void {
    this.nav.replaceChildren(...SECTIONS.map(([id, label]) => {
      const button = this.el("button", "settings-nav-item");
      button.type = "button";
      button.textContent = label;
      button.dataset.section = id;
      button.setAttribute("aria-current", String(id === this.section));
      button.addEventListener("click", () => { this.section = id; void this.load(); });
      return button;
    }));
    this.extensions?.dispose();
    this.extensions = null;
    this.body.dataset.section = this.section;
    this.body.dataset.scope = SCOPES[this.section] ?? "";
    if (this.section === "appearance") {
      this.body.replaceChildren(...appearanceView(this.doc, () => {
        const snapshot = this.appearanceSnapshot;
        if (snapshot === null || this.appearanceStale) return;
        const current = uiPrefs();
        const change: Partial<UiPrefs> = {};
        for (const key of ["glass", "theme", "mode", "density", "layout", "motion"] as const) {
          if (this.appearanceChanged.has(key) && current[key] !== snapshot[key]) Object.assign(change, { [key]: snapshot[key] });
        }
        if (Object.keys(change).length > 0) setUiPrefs(change);
        this.appearanceChanged.clear();
      }, (key) => { this.appearanceChanged.add(key); }));
      syncAppearance(this.body, uiPrefs());
      const reset = this.body.querySelector<HTMLButtonElement>("[data-action=restore-appearance]");
      if (reset) reset.disabled = this.appearanceStale;
      this.showTransparencyReason();
      return;
    }
    if (this.section === "agents") {
      this.body.replaceChildren(...this.agentsView());
      return;
    }
    if (this.section === "limits") {
      this.body.replaceChildren(this.text("p", "Как показывать лимиты CLI-агентов в боковой панели: " +
        "счётчик, пороги, цвета и пульсация. Действует во всех проектах этого браузера.", "settings-hint"));
      this.options.limits?.(this.body);
      return;
    }
    if (this.section === "concepts") {
      this.body.replaceChildren();
      void this.conceptsView();
      return;
    }
    if (this.section === "extensions") {
      this.body.replaceChildren();
      this.extensions = new ExtensionsView(this.body, this.client, this.project, this.target);
      this.target = null;
      return;
    }
    if (this.section === "web") {
      this.body.replaceChildren();
      void this.webView();
      return;
    }
    if (this.section === "cache") {
      this.body.replaceChildren();
      new CacheSettingsView(this.body, this.client, this.session, (text) => { this.say(text); });
      void this.economyView();
      return;
    }
    const config = this.config;
    if (config === null) {
      this.body.replaceChildren();
      return;
    }
    if (this.section === "log") {
      this.body.replaceChildren(...this.logView(config));
      return;
    }
    const tabs = segmented(this.doc, "Разрешения", [["actions", "Действия агентов"], ["rules", "Правила"]],
      this.permissions, (value) => { this.permissions = value; this.render(); });
    this.body.replaceChildren(tabs, ...(this.permissions === "rules"
      ? this.rulesView(config) : this.actionsView(config)));
  }

  /** Registered profiles and the CLIs found on this computer; a new profile is added here. */
  private agentsView(): HTMLElement[] {
    const profiles = this.options.profiles?.() ?? [];
    const detected = this.options.detected?.() ?? [];
    const list = this.el("ul", "settings-cards");
    for (const name of profiles) {
      const item = this.el("li", "settings-card");
      const found = detected.find((agent) => agent.name === name);
      item.append(this.text("strong", name), this.text("small", found?.executable ?? "профиль зарегистрирован"));
      list.append(item);
    }
    if (profiles.length === 0) list.append(this.text("li", "Профилей пока нет.", "settings-hint"));
    const add = this.el("button", "settings-primary");
    add.type = "button";
    add.textContent = "+ Добавить профиль агента";
    add.hidden = this.options.addProfile === undefined;
    add.addEventListener("click", () => {
      this.dialog.close();
      this.options.addProfile?.();
    });
    const free = detected.filter((agent) => !profiles.includes(agent.name)).map((agent) => agent.name);
    return [this.text("p", "Профиль — CLI-агент, которого AConsole запускает в сессии. " +
      "Профиль выбирается при создании сессии и в её карточке.", "settings-hint"), list,
    ...(free.length > 0 ? [this.text("p", `Найдены на этом компьютере: ${free.join(", ")}.`, "settings-hint")] : []),
    add, fixParallelSetting(this.doc, this.client)];
  }

  /** Whether the web model of each concept may read project files. */
  private async conceptsView(): Promise<void> {
    let list: readonly { readonly slug: string; readonly title: string }[];
    try {
      const state = await this.client.request("concept.read", {}) as ConceptState;
      list = state.concepts ?? [];
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось загрузить концепции");
      return;
    }
    if (this.section !== "concepts") return;
    const rows = await Promise.all(list.map(async (item) => {
      const state = await this.client.request("concept.read", { slug: item.slug }) as ConceptState;
      return this.check(`${item.title}: модель может читать файлы проекта`, state.files === true, (on) => {
        void this.client.request("concept.configure", { slug: item.slug, files: on }).then(
          () => { this.say("Сохранено"); },
          (error: unknown) => { this.say(String(error)); void this.load(); });
      });
    })).catch((error: unknown) => {
      this.say(String(error));
      return [] as HTMLElement[];
    });
    if (this.section !== "concepts") return;
    this.body.replaceChildren(this.text("p", "Если доступ включён, текст файлов проекта, " +
      "которые запросит веб-модель, уходит на сайт модели.", "settings-hint"),
    rows.length > 0 ? this.group("Доступ к файлам", rows)
      : this.text("p", "Концепций пока нет: их создают в панели «Концепции».", "settings-hint"));
  }

  /** «Экономия контекста» of the open session: shorter tool answers for its agent. */
  private async economyView(): Promise<void> {
    const session = this.session();
    if (session === undefined) return;
    const day = new Date().toISOString().slice(0, 10);
    let on = false;
    try {
      const report = await this.client.request("usage.read", {
        session_id: session, scope: "session", tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
        period: { from: day, to: day }, bucket: "day",
        filters: { agent: [], model: [], session_ids: [], project_ids: [] },
      }) as { readonly settings?: { readonly context_economy?: boolean } };
      on = report.settings?.context_economy === true;
    } catch {
      return;
    }
    if (this.section !== "cache") return;
    this.body.append(this.group("Экономия контекста", [this.check(
      "Сжимать ответы инструментов AConsole для агента открытой сессии", on, (value) => {
        void this.client.request("usage.configure", { session_id: session, context_economy: value }).then(
          () => { this.say("Сохранено"); },
          (error: unknown) => { this.say(String(error)); void this.load(); });
      })]));
  }

  private actionsView(config: ApprovalConfig): HTMLElement[] {
    const value: ApprovalSettings = { ...config.settings, agents: { ...config.settings.agents } };
    const save = (): void => { void this.save(value); };
    const intro = this.text("p", "AConsole отвечает на вопросы CLI-агентов о разрешениях по правилам " +
      "или показывает вам карточку. Хуки ставятся при запуске сессии; изменения " +
      "здесь действуют сразу.", "settings-hint");
    const enabled = this.check("Отвечать на запросы разрешений агентов в AConsole", value.enabled,
      (on) => { value.enabled = on; save(); });
    const agents = this.group("Агенты", config.agents.map((agent) => this.check(
      AGENT_NAMES[agent] ?? agent, value.agents[agent] ?? false,
      (on) => { value.agents[agent] = on; save(); })));
    const modes = this.group("Режим", MODES.map(([id, label, hint]) => {
      const row = this.el("label", "settings-radio");
      const input = this.el("input");
      input.type = "radio";
      input.name = this.radio;
      input.checked = value.mode === id;
      input.addEventListener("change", () => { value.mode = id; showMode(); save(); });
      row.append(input, this.text("span", label), this.text("small", hint));
      return row;
    }));
    const threshold = this.select([["low", "Низкий"], ["medium", "Низкий и средний"]]);
    threshold.value = value.risk_threshold;
    threshold.addEventListener("change", () => { value.risk_threshold = threshold.value; save(); });
    const thresholdRow = this.labelled("Разрешать без вопроса", threshold);
    const levels = this.text("small", "Низкий: чтение внутри проекта. Средний: правки известных файлов " +
      "внутри проекта. Высокий: сеть, запуск программ и всё, что нельзя точно определить.", "settings-hint");
    modes.append(thresholdRow, levels);
    const presets = this.group("Разрешать без вопроса", [
      this.check("Чтение файлов внутри проекта", value.auto_read,
        (on) => { value.auto_read = on; save(); }),
      this.check("Правка файлов внутри проекта", value.auto_edit,
        (on) => { value.auto_edit = on; save(); }),
      this.check("Команды оболочки только для чтения (ls, cat, grep, git status, git diff…)",
        value.auto_safe_shell, (on) => { value.auto_safe_shell = on; save(); }),
    ]);
    const showMode = (): void => {
      thresholdRow.hidden = levels.hidden = value.mode !== "risk";
      presets.hidden = !["manual", "auto", "autonomous"].includes(value.mode);
    };
    showMode();
    const timeout = this.el("input");
    timeout.type = "number";
    timeout.min = "10";
    timeout.max = "840";
    timeout.value = String(value.timeout_s);
    timeout.addEventListener("change", () => { value.timeout_s = Number(timeout.value) || 300; save(); });
    const onTimeout = this.el("select");
    for (const [id, label] of [["native", "Спросить в терминале агента"], ["deny", "Отклонить"]] as const) {
      const option = this.el("option");
      option.value = id;
      option.textContent = label;
      option.selected = value.on_timeout === id;
      onTimeout.append(option);
    }
    onTimeout.addEventListener("change", () => { value.on_timeout = onTimeout.value; save(); });
    const cards = this.group("Карточки без ответа", [
      this.labelled("Ждать, секунд", timeout), this.labelled("Затем", onTimeout)]);
    const guards = this.group("Действует всегда", config.guards.map((line) =>
      this.text("p", line, "settings-guard")));
    return [intro, enabled, agents, modes, presets, cards, guards];
  }

  /** How agents of the sessions may ask web models in the person's browser accounts. */
  private async webView(): Promise<void> {
    let state: WebState;
    try {
      state = await this.client.request("web.list", {}) as WebState;
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось загрузить настройки");
      return;
    }
    if (this.section !== "web") return;
    const name = `${this.radio}-web`;
    const choices = this.group("Вопросы агентов к веб-моделям", WEB_POLICIES.map(([id, label, hint]) => {
      const row = this.el("label", "settings-radio");
      const input = this.el("input");
      input.type = "radio";
      input.name = name;
      input.checked = (state.agents ?? "session") === id;
      input.addEventListener("change", () => {
        void this.client.request("web.configure", { agents: id }).then(
          () => { this.say("Сохранено"); }, (error: unknown) => { this.say(String(error)); });
      });
      row.append(input, this.text("span", label), this.text("small", hint));
      return row;
    }));
    const sites = this.group("Автоматическая отправка по сайтам", state.providers.map((site) =>
      this.check(`${site.title}: отправлять и забирать ответ автоматически`, site.auto, (on) => {
        void this.client.request("web.configure", { provider_id: site.id, auto: on }).then(
          () => { this.say("Сохранено"); },
          (error: unknown) => { this.say(String(error)); void this.load(); });
      })));
    this.body.replaceChildren(this.text("p", "Агенты Claude Code, Codex и OpenCode могут задавать " +
      "вопросы веб-моделям от вашего аккаунта через расширение AConsole. Вопрос уходит на сайт; " +
      "страница AConsole с расширением должна быть открыта.", "settings-hint"), choices, sites);
  }

  private rulesView(config: ApprovalConfig): HTMLElement[] {
    const table = this.el("table", "settings-rules");
    const head = this.el("tr");
    for (const label of ["Действие", "Где", "Агент", "Вид", "Шаблон", ""]) head.append(this.text("th", label));
    table.append(head);
    for (const rule of config.rules) {
      const row = this.el("tr");
      row.dataset.effect = rule.effect;
      const remove = this.el("button", "settings-rule-delete");
      remove.type = "button";
      remove.textContent = "Удалить";
      remove.addEventListener("click", () => {
        void this.client.request("approval.deleteRule", { rule_id: rule.id })
          .then(() => this.load(), (error: unknown) => { this.say(String(error)); });
      });
      const cell = this.el("td");
      cell.append(remove);
      row.append(this.text("td", rule.effect), this.text("td", rule.scope),
        this.text("td", AGENT_NAMES[rule.agent] ?? (rule.agent || "любой")),
        this.text("td", rule.kind || "любой"), this.text("td", rule.pattern || "*"), cell);
      table.append(row);
    }
    if (config.rules.length === 0) {
      const empty = this.el("tr");
      const cell = this.text("td", "Правил пока нет. Нажмите «Запомнить» на карточке или добавьте правило ниже.");
      cell.colSpan = 6;
      empty.append(cell);
      table.append(empty);
    }
    return [this.text("p", "Шаблон команды — её начало (git commit, npm test); " +
      "шаблон файла — glob пути от корня проекта (src/*). Запрет всегда сильнее.",
    "settings-hint"), table, this.addRuleForm(config)];
  }

  private addRuleForm(config: ApprovalConfig): HTMLElement {
    const form = this.el("form", "settings-add-rule");
    const effect = this.select([["allow", "Разрешить"], ["deny", "Запретить"], ["ask", "Спросить меня"]]);
    const scope = this.select([["global", "Везде"], ["project", "Этот проект"]]);
    const agent = this.select([["", "Любой агент"], ...config.agents.map(
      (name) => [name, AGENT_NAMES[name] ?? name] as const)]);
    const kind = this.select([["shell", "Команда"], ["edit", "Правка файла"], ["read", "Чтение файла"],
      ["web", "Web"], ["mcp", "Инструмент MCP"], ["other", "Другой инструмент"], ["", "Любой"]]);
    const pattern = this.el("input");
    pattern.placeholder = "npm test";
    const add = this.el("button");
    add.type = "submit";
    add.textContent = "Добавить правило";
    form.append(effect, scope, agent, kind, pattern, add);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.client.request("approval.addRule", {
        effect: effect.value, scope: scope.value, agent: agent.value, kind: kind.value,
        pattern: pattern.value,
      }).then(() => this.load(), (error: unknown) => { this.say(String(error)); });
    });
    return form;
  }

  private logView(config: ApprovalConfig): HTMLElement[] {
    if (config.log.length === 0) return [this.text("p", "Решений пока нет.", "settings-hint")];
    const list = this.el("ol", "settings-log");
    for (const entry of config.log) {
      const item = this.el("li");
      item.dataset.decision = entry.decision;
      const time = new Date(entry.at_ms).toLocaleTimeString();
      const decision = entry.decision === "none" ? "to terminal" : entry.decision;
      item.append(this.text("span", `${time} · ${AGENT_NAMES[entry.agent] ?? entry.agent} · ` +
        `${decision} by ${entry.by}` + (entry.level === null ? "" :
          ` · ${(LEVEL_NAMES[entry.level] ?? entry.level).toLowerCase()}`), "settings-log-meta"),
      this.text("code", entry.summary), this.text("small", entry.reason));
      list.append(item);
    }
    return [list];
  }

  private async save(value: ApprovalSettings): Promise<void> {
    try {
      await this.client.request("approval.saveSettings", { ...value });
      this.say("Сохранено");
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось сохранить");
    }
  }

  private say(text: string): void {
    this.status.textContent = text;
  }

  private check(label: string, checked: boolean, change: (on: boolean) => void): HTMLElement {
    const row = this.el("label", "settings-check");
    const input = this.el("input");
    input.type = "checkbox";
    input.checked = checked;
    input.addEventListener("change", () => { change(input.checked); });
    row.append(input, this.text("span", label));
    return row;
  }

  private group(title: string, children: readonly HTMLElement[]): HTMLElement {
    const set = this.el("fieldset", "settings-group");
    set.append(this.text("legend", title), ...children);
    return set;
  }

  private labelled(label: string, control: HTMLElement): HTMLElement {
    const row = this.el("label", "settings-field");
    row.append(this.text("span", label), control);
    return row;
  }

  private select(options: readonly (readonly [string, string])[]): HTMLSelectElement {
    const select = this.el("select");
    for (const [value, label] of options) {
      const option = this.el("option");
      option.value = value;
      option.textContent = label;
      select.append(option);
    }
    return select;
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
