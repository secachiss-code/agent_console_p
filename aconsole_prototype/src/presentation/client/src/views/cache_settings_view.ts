/**
 * «Настройки → Кэширование»: the «Авто» switch, manual values for the project, a profile or
 * a model, the values in force per registered profile, and the local cache of the project.
 *
 * Every change saves the whole policy with the revision it was read at; a save from another
 * tab in between is refused and the section reads the policy again. Launch-time values apply
 * at the next launch of an agent, which the profile table says.
 */
import type { JsonValue, WsClient } from "../transport/ws_client";

type Values = Record<string, unknown>;
interface Policy {
  version: number;
  rev: number;
  auto: boolean;
  diagnostics_enabled: boolean;
  diagnostic_detail: string;
  local_capacity_mib: number;
  local_ttl_s: number;
  experiment_budget_tokens: number;
  defaults: Values;
  profiles: Record<string, Values>;
  models: Record<string, Values>;
}
interface FieldState {
  readonly value: unknown;
  readonly source: string;
  readonly support: string;
  readonly reason: string;
  readonly launch: boolean;
  readonly applied: boolean;
}
interface ProfileView {
  readonly profile: string;
  readonly kind: string;
  readonly version: string;
  readonly values: Readonly<Record<string, FieldState>>;
  readonly pending_restart: readonly string[];
}
interface LocalStats {
  readonly available: boolean;
  readonly entries: number;
  readonly bytes: number;
  readonly capacity: number;
  readonly hits: number;
  readonly misses: number;
  readonly evictions: number;
}
interface CacheSettings {
  readonly rev: number;
  readonly policy: Policy;
  readonly defaults: Values;
  readonly context_economy: boolean;
  readonly profiles: readonly ProfileView[];
  readonly local: LocalStats;
}

const CHOICES: readonly (readonly [string, string, readonly (readonly [string, string])[]])[] = [
  ["claude_main_ttl", "Claude Code: срок жизни кэша основной сессии",
    [["default", "как решит Claude Code"], ["5m", "5 минут"], ["1h", "1 час"]]],
  ["claude_subagent_ttl", "Claude Code: срок жизни кэша субагентов",
    [["default", "как решит Claude Code"], ["5m", "5 минут"], ["1h", "1 час"]]],
  ["ttl", "OpenCode: срок жизни кэша модели (settings.cache.ttl)",
    [["default", "по умолчанию"], ["5m", "5m"], ["1h", "1h"], ["30m", "30m"], ["12h", "12h"], ["24h", "24h"]]],
  ["opencode_cache_format", "OpenCode: формат кэша прокси (cacheFormat)",
    [["default", "автоматически"], ["anthropic", "anthropic"], ["alibaba", "alibaba"]]],
  ["provider_cache_mode", "Режим кэша провайдера (только стенд прямого API)",
    [["default", "по умолчанию"], ["implicit", "implicit"], ["explicit", "explicit"], ["off", "выключен (диагностика)"]]],
  ["cache_key_policy", "prompt_cache_key (только стенд прямого API)",
    [["default", "не задавать"], ["scope", "стабильная область"], ["custom", "своё пространство"]]],
];
const SUPPORT: Readonly<Record<string, string>> = {
  supported: "поддерживается", documented: "задокументировано, эффект не измерен",
  unknown: "неизвестно", unsupported: "не поддерживается",
};
const SOURCES: Readonly<Record<string, string>> = {
  model: "модель", profile: "профиль", project: "проект", default: "по умолчанию", auto: "Авто",
};

export class CacheSettingsView {
  private state: CacheSettings | null = null;
  private level = "project";
  private modelName = "";

  constructor(
    private readonly host: HTMLElement, private readonly client: WsClient,
    private readonly session: () => string | undefined, private readonly say: (text: string) => void,
  ) {
    void this.load();
  }

  private async load(): Promise<void> {
    const session = this.session();
    if (session === undefined) {
      this.host.replaceChildren(this.text("p", "Откройте сессию проекта, чтобы настроить кэширование.", "settings-hint"));
      return;
    }
    try {
      this.state = await this.client.request("cache.settings.read", { session_id: session }) as CacheSettings;
      this.render();
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось загрузить настройки кэширования");
    }
  }

  private async save(policy: Policy, economy?: boolean): Promise<void> {
    const session = this.session();
    if (session === undefined || this.state === null) return;
    try {
      this.state = await this.client.request("cache.settings.configure", {
        session_id: session, expected_rev: this.state.rev,
        policy: JSON.parse(JSON.stringify(policy)) as JsonValue,
        ...(economy === undefined ? {} : { context_economy: economy }),
      }) as CacheSettings;
      this.say("Сохранено");
      this.render();
    } catch (error) {
      this.say(error instanceof Error ? error.message : "Не удалось сохранить");
      await this.load();
    }
  }

  private render(): void {
    const state = this.state;
    if (state === null) return;
    const policy: Policy = structuredClone(state.policy);
    const commit = (): void => { void this.save(policy); };
    const intro = this.text("p", "AConsole следит за кэшем провайдеров и может уменьшить повторную " +
      "передачу контекста. «Авто» включает бесплатные меры и меняет платные настройки только при " +
      "достаточных наблюдениях и ожидаемой выгоде; прогрев «Авто» не включает.", "settings-hint");
    const main = this.group("Режим", [
      this.check("Авто", policy.auto, (on) => { policy.auto = on; commit(); }),
      this.check("Экономия контекста (компактные ответы о проекте)", state.context_economy,
        (on) => { void this.save(policy, on); }),
      this.check("Диагностика кэша", policy.diagnostics_enabled,
        (on) => { policy.diagnostics_enabled = on; commit(); }),
      this.check("Прогрев сессии (дополнительные запросы, только OpenCode)",
        policy.defaults.warming_enabled === true,
        (on) => { policy.defaults.warming_enabled = on; commit(); }),
    ]);
    this.host.replaceChildren(intro, main, this.manual(policy, commit), this.warming(policy, commit),
      this.local(policy, commit, state.local), this.profiles(state.profiles), this.reset());
  }

  /** Manual values of the chosen level; a profile or model level may inherit each value. */
  private manual(policy: Policy, commit: () => void): HTMLElement {
    const profiles = this.state?.profiles.map((row) => row.profile) ?? [];
    const level = this.select([["project", "Проект"],
      ...profiles.map((name) => [`profile:${name}`, `Профиль ${name}`] as const), ["model", "Модель…"]]);
    level.value = this.level;
    const model = this.el("input");
    model.placeholder = "provider/model или имя модели";
    model.value = this.modelName;
    model.hidden = this.level !== "model";
    level.addEventListener("change", () => { this.level = level.value; this.render(); });
    model.addEventListener("change", () => { this.modelName = model.value.trim(); this.render(); });
    const values = this.values(policy);
    const inherit = this.level !== "project";
    const rows = CHOICES.map(([field, label, options]) => {
      const select = this.select([...(inherit ? [["", "наследовать"] as const] : []), ...options]);
      select.value = typeof values?.[field] === "string" ? values[field] : inherit ? "" : "default";
      select.disabled = values === null;
      select.addEventListener("change", () => {
        const target = this.values(policy, true);
        if (target === null) return;
        if (select.value === "") Reflect.deleteProperty(target, field);
        else target[field] = select.value;
        commit();
      });
      return this.labelled(label, select);
    });
    const conditional = this.check("Условные ответы MCP (if_none_match → «без изменений»)",
      values?.conditional_reads === true, (on) => {
        const target = this.values(policy, true);
        if (target !== null) { target.conditional_reads = on; commit(); }
      });
    const stable = this.check("Стабильная структура контекста AConsole", values?.stable_context !== false,
      (on) => {
        const target = this.values(policy, true);
        if (target !== null) { target.stable_context = on; commit(); }
      });
    return this.group("Ручные настройки", [this.labelled("Уровень", level), model,
      this.text("small", "Приоритет: модель → профиль → проект → по умолчанию. В режиме «Авто» " +
        "ручные значения сохраняются и вернутся при его выключении.", "settings-hint"),
      conditional, stable, ...rows]);
  }

  private warming(policy: Policy, commit: () => void): HTMLElement {
    const values = policy.defaults;
    const number = (field: string, label: string, fallback: number): HTMLElement => {
      const input = this.el("input");
      input.type = "number";
      input.min = "0";
      input.value = String(typeof values[field] === "number" ? values[field] : fallback);
      input.addEventListener("change", () => { values[field] = Math.max(0, Number(input.value) || 0); commit(); });
      return this.labelled(label, input);
    };
    const duration = (field: string, label: string, fallback: string): HTMLElement => {
      const input = this.el("input");
      input.value = typeof values[field] === "string" ? values[field] : fallback;
      input.addEventListener("change", () => { values[field] = input.value.trim(); commit(); });
      return this.labelled(label, input);
    };
    return this.group("Прогрев", [
      this.text("small", "Прогрев расходует реальные запросы и квоту. Он передаётся OpenCode при " +
        "следующем запуске; Claude Code и Codex своего прогрева не предлагают.", "settings-hint"),
      duration("warming_interval", "Интервал (auto или 4m)", "auto"),
      duration("warming_duration", "Окно после последнего запроса", "30m"),
      number("warming_max_requests", "Не больше запросов прогрева", 7),
      number("warming_budget_tokens", "Бюджет токенов прогрева (0 — без ограничения)", 0),
      number("min_quota_remaining", "Остановить при остатке квоты, %", 20),
    ]);
  }

  private local(policy: Policy, commit: () => void, stats: LocalStats): HTMLElement {
    const capacity = this.select([["8", "8 МиБ"], ["16", "16 МиБ"], ["32", "32 МиБ"], ["64", "64 МиБ"]]);
    capacity.value = String(policy.local_capacity_mib);
    capacity.addEventListener("change", () => { policy.local_capacity_mib = Number(capacity.value); commit(); });
    const ttl = this.el("input");
    ttl.type = "number";
    ttl.min = "0";
    ttl.max = "86400";
    ttl.value = String(policy.local_ttl_s);
    ttl.addEventListener("change", () => { policy.local_ttl_s = Number(ttl.value) || 0; commit(); });
    const clear = this.el("button", "settings-cache-clear");
    clear.type = "button";
    clear.textContent = "Очистить временный кэш проекта";
    clear.addEventListener("click", () => {
      const session = this.session();
      if (session === undefined) return;
      void this.client.request("cache.local.clear", { session_id: session }).then(
        () => { this.say("Временный кэш очищен"); void this.load(); },
        (error: unknown) => { this.say(String(error)); });
    });
    const line = stats.available
      ? `Записей ${stats.entries}, ${stats.bytes.toLocaleString("ru")} байт из ${stats.capacity.toLocaleString("ru")}; ` +
        `попаданий ${stats.hits}, промахов ${stats.misses}, вытеснено ${stats.evictions}.`
      : "Недоступен: нет безопасного tmpfs, ответы считаются заново.";
    return this.group("Локальный кэш", [this.labelled("Объём", capacity),
      this.labelled("Срок жизни записи, с (0 — пока открыт проект)", ttl), this.text("p", line, "settings-hint"), clear]);
  }

  private profiles(rows: readonly ProfileView[]): HTMLElement {
    const table = this.el("table", "settings-rules settings-cache-profiles");
    const head = this.el("tr");
    for (const label of ["Профиль", "Параметр", "Значение", "Источник", "Поддержка"]) head.append(this.text("th", label));
    table.append(head);
    for (const row of rows) {
      for (const [field, item] of Object.entries(row.values)) {
        if (!item.launch && !["conditional_reads", "stable_context"].includes(field)) continue;
        const line = this.el("tr");
        line.dataset.support = item.support;
        line.title = item.reason;
        line.append(this.text("td", `${row.profile}${row.version ? ` · ${row.version}` : ""}`),
          this.text("td", field), this.text("td", show(item.value)),
          this.text("td", SOURCES[item.source] ?? item.source), this.text("td", SUPPORT[item.support] ?? item.support));
        table.append(line);
      }
    }
    const pending = rows.filter((row) => row.pending_restart.length > 0)
      .map((row) => `${row.profile}: ${row.pending_restart.length}`);
    return this.group("Действует сейчас", [table, this.text("p", pending.length > 0
      ? `Изменения применятся после нового запуска агента (${pending.join(", ")} сессий).`
      : "Параметры запуска применяются при следующем запуске агента.", "settings-hint")]);
  }

  private reset(): HTMLElement {
    const button = this.el("button", "settings-cache-reset");
    button.type = "button";
    button.textContent = "Восстановить настройки по умолчанию";
    button.addEventListener("click", () => {
      void this.save({ version: 1, rev: 0, auto: false, diagnostics_enabled: true, diagnostic_detail: "basic",
        local_capacity_mib: 64, local_ttl_s: 1800, experiment_budget_tokens: 0, defaults: {}, profiles: {}, models: {} });
    });
    return button;
  }

  /** The values of the chosen level; ``create`` adds an empty override when it is missing. */
  private values(policy: Policy, create = false): Values | null {
    if (this.level === "project") return policy.defaults;
    const [table, name] = this.level === "model" ? [policy.models, this.modelName]
      : [policy.profiles, this.level.slice("profile:".length)];
    if (!name) return null;
    if (create && table[name] === undefined) table[name] = {};
    return table[name] ?? (create ? null : {});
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
    const node = this.host.ownerDocument.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}

function show(value: unknown): string {
  if (value === true) return "да";
  if (value === false) return "нет";
  if (Array.isArray(value)) return value.length > 0 ? value.join(", ") : "—";
  return value === null || value === undefined || value === "" ? "—" : String(value);
}
