/**
 * «Эффективность кэширования» of the Tokens panel: what the provider cache saved for the
 * exact requests of the slice, why it was lost, and the local cache of AConsole.
 *
 * Every figure comes from ``usage.read``; an unknown value is shown as unknown, a zero only
 * when it is a confirmed zero.
 */
import type { CacheCounters, LocalCacheStats, UsageReport } from "./usage_report_model";

const GAPS: Readonly<Record<string, string>> = {
  first: "Первый запрос", lt_1m: "До 1 мин", "1_5m": "1–5 мин", "5_30m": "5–30 мин",
  "30_120m": "30–120 мин", gt_2h: "Больше 2 ч", unknown: "Без диагностики",
};
const CAUSES: Readonly<Record<string, string>> = {
  model_changed: "Смена модели", compacted: "Сжатие истории", tools_changed: "Изменились инструменты",
  config_changed: "Изменилась конфигурация", effort_changed: "Смена effort", resumed: "Возобновление сессии",
  first_request: "Первый запрос сессии", ttl_expired: "Пауза дольше срока жизни кэша", unknown: "Не установлена",
};
const ORIGINS: Readonly<Record<string, string>> = {
  provider: "подтверждена провайдером", observed: "наблюдаемая", inferred: "предполагаемая", unknown: "неизвестная",
};

export function cacheSection(
  doc: Document, report: UsageReport, openSettings: () => void,
): HTMLElement {
  const el = <K extends keyof HTMLElementTagNameMap>(tag: K, name = "", text = ""): HTMLElementTagNameMap[K] => {
    const node = doc.createElement(tag);
    if (name) node.className = name;
    if (text) node.textContent = text;
    return node;
  };
  const box = el("details", "usage-cache");
  const cache = report.cache;
  const rate = cache?.known === true ? percent(cache.r_tokens ?? null) : "неизвестна";
  box.append(el("summary", "", `Эффективность кэширования: доля чтения ${rate}`));
  const settings = el("button", "usage-cache-settings", "Настройки кэширования");
  settings.type = "button";
  settings.addEventListener("click", openSettings);
  box.append(settings);
  if (cache === undefined || !cache.known) {
    box.append(el("p", "", "Диагностика кэша неизвестна: база проекта старше версии 0.2.27."));
    return box;
  }
  const facts = el("dl", "usage-cache-facts");
  const add = (term: string, text: string): void => {
    facts.append(el("dt", "", term), el("dd", "", text));
  };
  add("Полный ввод", whole(cache.input));
  add("Чтение кэша", whole(cache.cache_read));
  add("Запись в кэш", whole(cache.cache_write));
  add("Свежий ввод", whole(cache.fresh));
  add("Вывод", whole(cache.output));
  add("Подтверждённых запросов", whole(cache.requests));
  add("Доля чтения по токенам", percent(cache.r_tokens ?? null));
  add("Запросы с чтением кэша", percent(cache.r_requests ?? null));
  add("С диагностикой", `${whole(cache.diagnosed)} из ${whole(cache.requests)}`);
  const ttl = cache.ttl_writes;
  add("Запись по сроку жизни", ttl === undefined || (ttl["5m"] === null && ttl["1h"] === null)
    ? "неизвестна" : `5 мин: ${whole(ttl["5m"])} · 1 ч: ${whole(ttl["1h"])}`);
  add("Прогрев", cache.warming?.known === true
    ? `${whole(cache.warming.requests)} запросов` : "не измеряется: прогрев AConsole не включал");
  if ((cache.inconsistent ?? 0) > 0) {
    add("Несогласованные счётчики", `${whole(cache.inconsistent)} запросов (части записи не сходятся с общим числом)`);
  }
  box.append(facts);
  box.append(table(el, "По паузе перед запросом", ["Пауза", "Запросов", "Доля чтения", "Свежий ввод + запись"],
    (cache.gaps ?? []).map((row) => [GAPS[row.gap] ?? row.gap, whole(row.requests), bar(el, row),
      whole(row.fresh + row.cache_write)])));
  box.append(table(el, "Причины потери кэша", ["Причина", "Основание", "Запросов", "Свежий ввод + запись"],
    (cache.causes ?? []).map((row) => [CAUSES[row.cause] ?? row.cause, ORIGINS[row.origin] ?? row.origin,
      whole(row.requests), whole(row.fresh + row.cache_write)]),
  "Потерь кэша не найдено: запросы с большим вводом читали больше половины из кэша."));
  box.append(table(el, "По моделям", ["Модель", "Запросов", "Доля чтения", "Свежий ввод"],
    (cache.models ?? []).map((row) => [row.model, whole(row.requests), bar(el, row), whole(row.fresh)])));
  box.append(local(el, report.local_cache, report.context?.deliveries ?? []));
  box.append(el("p", "usage-purpose", "Причины — корреляции из журналов агентов, а не доказательство: "
    + "«наблюдаемая» значит, что событие было в журнале перед запросом; «предполагаемая» — по паузе "
    + "или первому запросу. Денежная оценка не показывается без известных ставок."));
  return box;
}

type Make = <K extends keyof HTMLElementTagNameMap>(tag: K, name?: string, text?: string) => HTMLElementTagNameMap[K];

function table(el: Make, title: string, head: readonly string[],
  rows: readonly (readonly (string | HTMLElement)[])[], empty = "Данных нет."): HTMLElement {
  const section = el("section", "usage-cache-table");
  section.append(el("h4", "", title));
  if (rows.length === 0) {
    section.append(el("p", "", empty));
    return section;
  }
  const grid = el("table");
  const line = (tag: "th" | "td", cells: readonly (string | HTMLElement)[]): HTMLElement => {
    const row = el("tr");
    for (const cell of cells) {
      const node = el(tag);
      node.append(cell);
      row.append(node);
    }
    return row;
  };
  grid.append(line("th", head), ...rows.map((cells) => line("td", cells)));
  section.append(grid);
  return section;
}

function bar(el: Make, row: CacheCounters): HTMLElement {
  const cell = el("span", "usage-cache-rate");
  const fill = el("span", "usage-cache-bar");
  fill.style.width = `${Math.max(0, Math.min(100, row.r_tokens ?? 0))}%`;
  cell.append(fill, el("span", "", percent(row.r_tokens)));
  return cell;
}

function local(el: Make, stats: LocalCacheStats | undefined,
  deliveries: readonly { readonly answers: number; readonly unchanged?: number }[]): HTMLElement {
  const section = el("section", "usage-cache-table");
  section.append(el("h4", "", "Локальный кэш AConsole и ответы MCP"));
  const facts = el("dl", "usage-cache-facts");
  const add = (term: string, text: string): void => {
    facts.append(el("dt", "", term), el("dd", "", text));
  };
  if (stats === undefined) add("Временный кэш", "не показывается для всех проектов");
  else if (!stats.available) add("Временный кэш", "недоступен: нет безопасного tmpfs, ответы считаются заново");
  else {
    add("Записей", `${whole(stats.entries)} · ${whole(stats.bytes)} байт из ${whole(stats.capacity)}`);
    add("Попаданий / промахов", `${whole(stats.hits)} / ${whole(stats.misses)}`);
    add("Истекло / вытеснено / отклонено", `${whole(stats.expired)} / ${whole(stats.evictions)} / ${whole(stats.rejected)}`);
  }
  const answers = deliveries.reduce((sum, row) => sum + row.answers, 0);
  const same = deliveries.reduce((sum, row) => sum + (row.unchanged ?? 0), 0);
  add("Ответов о проекте", `${whole(answers)}, из них «без изменений» ${whole(same)}`);
  section.append(facts);
  return section;
}

function whole(value: number | null | undefined): string {
  return value === null || value === undefined ? "неизвестно" : value.toLocaleString("ru");
}

function percent(value: number | null): string {
  return value === null ? "—" : `${value.toLocaleString("ru", { maximumFractionDigits: 1 })}%`;
}
