/**
 * The Tokens panel: how much work was bought, when, and by whom.
 *
 * Two charts show the whole period; one interval can be selected on both. The
 * summary, breakdowns and table describe the current slice: the selected
 * interval (or the period) under the active filters. Every figure is a sum the
 * server built from the same rows. Re-reading the cache is counted apart: each
 * request sends the whole conversation again, so it is 10–50 times larger than
 * the new text and would hide it in a common total.
 */

import { settingsLink } from "../ui/glass";
import { cacheSection } from "./usage_cache_section";
import {
  activeFilters, compact, deliveryModes, full, groupName, periodName, requests, sortRows, sourceCounts,
  stateName, tokens, type GroupKind, type SortColumn, type UsageCounters, type UsageEvent,
  type UsageFilters, type UsageInterval, type UsageReport, type UsageSort, type UsageStep,
} from "./usage_report_model";

export { compact } from "./usage_report_model";

export interface UsageEventsState {
  readonly key: string;
  readonly title: string;
  readonly rows: readonly UsageEvent[];
  readonly next: string;
  readonly loading: boolean;
  readonly error: string;
}
export interface UsageViewState {
  readonly base: UsageReport;
  readonly slice: UsageReport;
  readonly selected: string | null;
  readonly filters: UsageFilters;
  readonly sort: UsageSort;
  readonly events: UsageEventsState | null;
  readonly unavailable: boolean;
}
export interface UsageActions {
  select(key: string | null): void;
  filter(kind: GroupKind, id: string): void;
  sort(column: SortColumn): void;
  openEvents(row: UsageInterval): void;
  moreEvents(): void;
  closeEvents(): void;
  economy(on: boolean): void;
  /** Open «Настройки → Кэширование». */
  cacheSettings?(): void;
}

type Series = readonly (readonly [Exclude<keyof UsageCounters, "known" | "requests_incomplete"
  | "cache_read_pct" | "cost_usd_est">, string, string])[];

const NEW_SERIES: Series = [
  ["fresh", "Свежий ввод", "var(--usage-fresh)"],
  ["cache_write", "Запись в кэш", "var(--usage-write)"],
  ["output", "Вывод модели", "var(--usage-output)"],
];
const READ_SERIES: Series = [["cache_read", "Чтение кэша", "var(--usage-read)"]];
const COLUMNS: readonly (readonly [SortColumn, string])[] = [
  ["key", "Период"], ["requests", "Запросы"], ["fresh", "Свежий ввод"], ["cache_write", "Запись в кэш"],
  ["cache_read", "Чтение кэша"], ["output", "Вывод"], ["new", "Новые токены"], ["full", "Полный объём"],
];
const SVG = "http://www.w3.org/2000/svg";
const WIDTH = 760;
const LEFT = 62;

/** A round axis maximum: 1, 2 or 5 times a power of ten. */
function ceiling(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((factor) => factor * power).find((limit) => limit >= value) ?? value;
}

/** New tokens: what was not in the conversation before. Cache reads are not part of it. */
export const worked = (row: Pick<UsageCounters, "fresh" | "cache_write" | "output">): number =>
  row.fresh + row.cache_write + row.output;

export class UsageReportView {
  private readonly root: HTMLElement;

  constructor(host: HTMLElement, private readonly actions: UsageActions) {
    this.root = host.ownerDocument.createElement("div");
    this.root.className = "usage-view";
    host.append(this.root);
  }

  /** Replace every figure at once; focus and open sections stay where they were. */
  render(state: UsageViewState): void {
    const focused = this.root.ownerDocument.activeElement;
    const focusKey = focused !== null && this.root.contains(focused)
      ? focused.getAttribute("data-focus-key") ?? undefined : undefined;
    const open = new Set(Array.from(this.root.querySelectorAll("details[open]"),
      (box) => box.className));
    this.root.dataset.dimension = state.base.scope;
    if (state.unavailable) {
      this.root.replaceChildren(this.el("p", "usage-unavailable",
        "Данные недоступны: последний ответ не подтвердил расход, который был показан раньше."),
        this.coverage(state.slice));
    } else {
      const slice = state.slice;
      const groups: GroupKind[] = state.base.scope === "all" ? ["agent", "model", "project"]
        : state.base.scope === "session" ? ["agent", "model"] : ["agent", "model", "session"];
      this.root.replaceChildren(
        this.filters(state), this.tiles(slice, state.selected),
        this.chart("Новые токены", state, NEW_SERIES, 190),
        this.chart("Повторное чтение кэша", state, READ_SERIES, 110),
        ...groups.map((kind) => this.breakdown(kind, slice, state.filters)),
        this.quota(state.base), this.planUsage(slice), this.table(state), ...(state.events ? [this.eventList(state.events)] : []),
        ...(state.base.scope === "all" ? [] : [this.economy(state)]),
        cacheSection(this.root.ownerDocument, { ...slice, local_cache: state.base.local_cache },
          () => { this.actions.cacheSettings?.(); }),
        this.coverage(slice), this.explanation(),
      );
    }
    this.root.querySelectorAll("details").forEach((box) => {
      if (open.has(box.className)) box.open = true;
    });
    if (focusKey !== undefined) {
      this.root.querySelector<HTMLElement | SVGElement>(
        `[data-focus-key="${CSS.escape(focusKey)}"]`)?.focus();
    }
  }

  private filters(state: UsageViewState): HTMLElement {
    const box = this.el("div", "usage-filters");
    const active = activeFilters(state.filters);
    if (state.selected === null && active.length === 0) {
      box.append(this.el("span", "", "Срез: весь период, без фильтров."));
      return box;
    }
    box.append(this.el("span", "", "Срез:"));
    const chip = (text: string, key: string, drop: () => void) => {
      const button = this.el("button", "usage-chip", `${text} ×`);
      button.type = "button";
      button.dataset.focusKey = key;
      button.setAttribute("aria-label", `Убрать: ${text}`);
      button.addEventListener("click", drop);
      box.append(button);
    };
    if (state.selected !== null) {
      chip(periodName(state.selected), "chip:period", () => { this.actions.select(null); });
    }
    for (const [kind, id] of active) {
      chip(groupName(kind, id, state.base.names), `chip:${kind}:${id}`,
        () => { this.actions.filter(kind, id); });
    }
    return box;
  }

  private tiles(slice: UsageReport, selected: string | null): HTMLElement {
    const box = this.el("div", "usage-tiles");
    const summary = slice.summary;
    const coverage = slice.coverage;
    const share = summary.cache_read_pct;
    const title = selected === null ? "за период" : periodName(selected);
    for (const [name, value, note] of [
      ["Новые токены", tokens(summary.new, summary, coverage), `${title} · запросов: ${requests(summary)}`],
      ["Свежий ввод", tokens(summary.fresh, summary, coverage), ""],
      ["Запись в кэш", tokens(summary.cache_write, summary, coverage), ""],
      ["Вывод модели", tokens(summary.output, summary, coverage), ""],
      ["Чтение кэша", tokens(summary.cache_read, summary, coverage), ""],
      ["Полный объём", tokens(summary.full, summary, coverage),
        share === null || !summary.known ? "" : `чтение кэша — ${share.toLocaleString("ru")}%`],
    ] as const) {
      const tile = this.el("div", "usage-tile");
      tile.append(this.el("span", "usage-tile-name", name), this.el("strong", "", value));
      if (note) tile.append(this.el("span", "", note));
      box.append(tile);
    }
    return box;
  }

  private chart(title: string, state: UsageViewState, series: Series, height: number): HTMLElement {
    const buckets = state.base.series;
    const figure = this.el("figure", "usage-chart");
    const caption = this.el("figcaption", "", title);
    if (series.length > 1) {
      const legend = this.el("span", "usage-legend");
      for (const [, name, color] of series) {
        const item = this.el("span", "", name);
        item.style.setProperty("--mark", color);
        legend.append(item);
      }
      caption.append(legend);
    }
    const total = (bucket: UsageInterval) => series.reduce((sum, [key]) => sum + bucket[key], 0);
    const top = ceiling(Math.max(0, ...buckets.map(total)));
    const base = height - 22;
    const scale = (base - 10) / top;
    const svg = this.svg("svg", { viewBox: `0 0 ${WIDTH} ${height}`, role: "group",
      "aria-label": `${title}. Стрелками выбирается период, Enter выделяет его.` });
    for (const part of [0, 0.5, 1]) {
      const y = base - part * top * scale;
      svg.append(this.svg("line", { x1: LEFT, x2: WIDTH, y1: y, y2: y, class: "usage-grid" }),
        this.svg("text", { x: LEFT - 8, y: y + 4, "text-anchor": "end" }, compact(part * top)));
    }
    const tip = this.el("div", "usage-tip");
    tip.hidden = true;
    const band = (WIDTH - LEFT) / Math.max(1, buckets.length);
    const bar = Math.min(24, band * 0.7);
    const every = Math.ceil(buckets.length / 10);
    const chartId = series[0]?.[0] ?? "chart";
    buckets.forEach((bucket, index) => {
      const x = LEFT + band * index + (band - bar) / 2;
      const picked = state.selected === bucket.key;
      const dim = state.selected !== null && !picked;
      let y = base;
      const shown = series.filter(([key]) => bucket[key] * scale >= 0.5);
      shown.forEach(([key, , color], position) => {
        const size = bucket[key] * scale;
        const last = position === shown.length - 1;
        // The gap is taken from the segment above, so the stack keeps its true height.
        const gap = position === 0 || size <= 3 ? 0 : 2;
        const tall = size - gap;
        const round = last ? Math.min(4, tall, bar / 2) : 0;
        svg.append(this.svg("path", { fill: color, class: dim ? "usage-dim" : "",
          d: `M${x} ${y - gap}v${-(tall - round)}`
            + `q0 ${-round} ${round} ${-round}h${bar - 2 * round}q${round} 0 ${round} ${round}`
            + `v${tall - round}z` }));
        y -= size;
      });
      if ((buckets.length - 1 - index) % every === 0) {
        const last = index === buckets.length - 1;
        svg.append(this.svg("text", { x: last ? WIDTH : x + bar / 2, y: height - 5,
          "text-anchor": last ? "end" : "middle" }, periodName(bucket.key).replace(/ \d{4}$/, "")));
      }
      const values = [...series.map(([key, name]) => `${name}: ${full(bucket[key])}`),
        `Запросов: ${requests(bucket)}`];
      const hit = this.svg("rect", { x: LEFT + band * index, y: 0, width: band, height: base,
        class: picked ? "usage-hit usage-picked" : "usage-hit", tabindex: 0, role: "button",
        "aria-pressed": String(picked), "data-focus-key": `bar:${chartId}:${bucket.key}`,
        "aria-label": `${periodName(bucket.key)}. ${values.join(". ")}` });
      const show = () => {
        tip.replaceChildren(this.el("strong", "", periodName(bucket.key)),
          ...values.map((text) => this.el("span", "", text)));
        tip.style.left = `${Math.min(78, (LEFT + band * index) / WIDTH * 100)}%`;
        tip.hidden = false;
      };
      const pick = () => { this.actions.select(picked ? null : bucket.key); };
      hit.addEventListener("pointerenter", show);
      hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", () => { tip.hidden = true; });
      hit.addEventListener("blur", () => { tip.hidden = true; });
      hit.addEventListener("click", pick);
      hit.addEventListener("keydown", (event) => {
        const key = (event as KeyboardEvent).key;
        if (key === "Enter" || key === " ") { event.preventDefault(); pick(); }
        if (key === "ArrowRight" || key === "ArrowLeft") {
          event.preventDefault();
          const next = buckets[index + (key === "ArrowRight" ? 1 : -1)];
          if (next) svg.querySelector<SVGElement>(
            `[data-focus-key="${CSS.escape(`bar:${chartId}:${next.key}`)}"]`)?.focus();
        }
      });
      svg.append(hit);
    });
    const plot = this.el("div", "usage-plot");
    plot.append(svg, tip);
    figure.append(caption, plot);
    return figure;
  }

  private breakdown(kind: GroupKind, slice: UsageReport, filters: UsageFilters): HTMLElement {
    const items = slice.breakdown[kind] ?? [];
    const whole = items.reduce((sum, item) => sum + item.new, 0);
    const section = this.el("section", "usage-breakdown");
    section.dataset.kind = kind;
    section.append(this.el("h3", "", {
      agent: "По агентам", model: "По моделям", session: "По сессиям", project: "По проектам",
    }[kind]));
    const chosen = new Set(activeFilters(filters).filter(([own]) => own === kind).map(([, id]) => id));
    for (const item of items) {
      const part = whole > 0 ? item.new / whole * 100 : 0;
      const name = groupName(kind, item.id, slice.names);
      const line = this.el("button", "usage-part");
      line.type = "button";
      line.dataset.focusKey = `group:${kind}:${item.id}`;
      line.setAttribute("aria-pressed", String(chosen.has(item.id)));
      line.title = `Запросов: ${requests(item)}. Чтение кэша: ${full(item.cache_read)}. `
        + (chosen.has(item.id) ? "Нажмите, чтобы убрать фильтр." : "Нажмите, чтобы оставить только это.");
      const track = this.el("span", "usage-track");
      const fill = this.el("span", "");
      fill.style.width = `${part}%`;
      track.append(fill);
      line.append(this.el("span", "usage-part-name", name), track,
        this.el("span", "usage-part-value",
          `${compact(item.new)} · ${part.toLocaleString("ru", { maximumFractionDigits: 1 })}%`));
      line.addEventListener("click", () => { this.actions.filter(kind, item.id); });
      section.append(line);
    }
    if (items.length === 0) section.append(this.el("p", "", "В этом срезе расхода нет."));
    return section;
  }

  private quota(report: UsageReport): HTMLElement {
    const box = this.el("details", "usage-quota");
    box.append(this.el("summary", "", "Квоты подписок"));
    const severity: Readonly<Record<string, string>> = { ok: "норма", warn: "внимание", critical: "критично" };
    for (const window of report.quota ?? []) {
      box.append(this.el("p", "", `${window.profile_id} · ${window.window_kind}: `
        + `${window.used_percent.toLocaleString("ru")}% · ${severity[window.severity] ?? window.severity} · сброс `
        + new Date(window.resets_at_ms).toLocaleString("ru")
        + " · получено " + new Date(window.observed_at_ms).toLocaleString("ru")));
    }
    if (!report.quota?.length) box.append(this.el("p", "", "Подтверждённых окон нет."));
    return box;
  }

  private planUsage(slice: UsageReport): HTMLElement {
    const box = this.el("details", "usage-plan");
    box.append(this.el("summary", "", "Расход по узлам плана и попыткам"));
    const table = this.el("table", "");
    const line = (tag: "th" | "td", values: readonly string[]) => {
      const row = this.el("tr", "");
      row.append(...values.map((value) => this.el(tag, "", value)));
      return row;
    };
    table.append(line("th", ["Проект", "План", "Узел", "Попытка", "Запросы",
      "Свежий ввод", "Запись в кэш", "Чтение кэша", "Вывод", "Новые токены"]));
    for (const row of [...(slice.plan_usage ?? [])].sort((a, b) => b.new - a.new)) {
      table.append(line("td", [slice.names[row.project_id] ?? row.project_id,
        row.plan_title ?? row.plan_id ?? "—", row.node_title ?? row.plan_node_id ?? "Без привязки к плану",
        row.attempt_no === null ? "—" : String(row.attempt_no), requests(row),
        ...[row.fresh, row.cache_write, row.cache_read, row.output, row.new].map(full)]));
    }
    box.append(table);
    return box;
  }

  private table(state: UsageViewState): HTMLElement {
    const box = this.el("details", "usage-table");
    const table = this.el("table", "");
    const head = this.el("tr", "");
    for (const [column, title] of COLUMNS) {
      const cell = this.el("th", "");
      const sorted = state.sort.column === column;
      cell.setAttribute("aria-sort", sorted ? (state.sort.descending ? "descending" : "ascending") : "none");
      const button = this.el("button", "usage-sort", title + (sorted ? (state.sort.descending ? " ↓" : " ↑") : ""));
      button.type = "button";
      button.dataset.focusKey = `sort:${column}`;
      button.addEventListener("click", () => { this.actions.sort(column); });
      cell.append(button);
      head.append(cell);
    }
    table.append(head);
    const rows = sortRows(state.slice.series.filter((row) => row.events > 0), state.sort);
    for (const row of rows) {
      const line = this.el("tr", "");
      const name = this.el("button", "usage-row-open", periodName(row.key));
      name.type = "button";
      name.dataset.focusKey = `row:${row.key}`;
      name.setAttribute("aria-label", `События за ${periodName(row.key)}`);
      name.addEventListener("click", () => { this.actions.openEvents(row); });
      const first = this.el("td", "");
      first.append(name);
      line.append(first, ...[requests(row), ...[row.fresh, row.cache_write, row.cache_read, row.output,
        row.new, row.full].map(full)].map((text) => this.el("td", "", text)));
      table.append(line);
    }
    box.append(this.el("summary", "", "Таблица с точными числами"), table);
    if (rows.length === 0) box.append(this.el("p", "", "В этом срезе расхода нет."));
    return box;
  }

  private eventList(events: UsageEventsState): HTMLElement {
    const section = this.el("section", "usage-events");
    const head = this.el("h3", "", `События: ${events.title}`);
    const close = this.el("button", "", "Закрыть");
    close.type = "button";
    close.dataset.focusKey = "events:close";
    close.addEventListener("click", () => { this.actions.closeEvents(); });
    head.append(" ", close);
    section.append(head);
    const table = this.el("table", "");
    const line = (tag: "th" | "td", cells: readonly string[]) => {
      const row = this.el("tr", "");
      row.append(...cells.map((text) => this.el(tag, "", text)));
      return row;
    };
    table.append(line("th", ["Время", "Сессия", "Модель", "Свежий ввод", "Запись в кэш",
      "Чтение кэша", "Вывод", "Привязка"]));
    for (const event of events.rows) {
      const session = event.attribution === "unattributed" ? "Без привязки к сессии"
        : event.session_title ?? `Удалённая сессия ${(event.session_id ?? "").slice(-6)}`;
      table.append(line("td", [new Date(event.at_ms).toLocaleString("ru"), session,
        event.model, ...[event.fresh, event.cache_write, event.cache_read, event.output].map(full),
        event.plan === "bound" ? `${event.plan_node_id ?? "Узел плана"} · попытка ${event.attempt_no ?? "—"}` : "Без привязки к плану"]));
    }
    section.append(table);
    if (events.error) section.append(this.el("p", "workspace-status", events.error));
    if (events.loading) section.append(this.el("p", "workspace-status", "Загрузка…"));
    else if (events.rows.length === 0 && !events.error) section.append(this.el("p", "", "Событий нет."));
    if (events.next && !events.loading) {
      const more = this.el("button", "", "Показать ещё");
      more.type = "button";
      more.dataset.focusKey = "events:more";
      more.addEventListener("click", () => { this.actions.moreEvents(); });
      section.append(more);
    }
    return section;
  }

  private economy(state: UsageViewState): HTMLElement {
    const box = this.el("details", "usage-economy");
    const on = state.base.settings?.context_economy ?? false;
    box.append(this.el("summary", "", `Экономия контекста: ${on ? "включена" : "выключена"}`));
    const label = this.el("label", "");
    const toggle = this.el("input", "");
    toggle.type = "checkbox";
    toggle.checked = on;
    toggle.dataset.focusKey = "economy";
    toggle.addEventListener("change", () => { this.actions.economy(toggle.checked); });
    label.append(toggle, " Отдавать агентам компактные ответы о проекте (до 8 КиБ; полный — по запросу)");
    box.append(label);
    box.append(settingsLink(box.ownerDocument, "cache", "Кэширование и экономия"));
    const modes = deliveryModes(state.slice.context?.deliveries ?? []);
    if (modes.length === 0) {
      box.append(this.el("p", "", "В этом периоде агенты не получали ответов о проекте."));
    } else {
      const table = this.el("table", "");
      const line = (tag: "th" | "td", cells: readonly string[]) => {
        const row = this.el("tr", "");
        row.append(...cells.map((text) => this.el(tag, "", text)));
        return row;
      };
      table.append(line("th", ["Режим", "Ответов", "Байт всего", "В среднем", "Усечено"]));
      for (const row of modes) {
        table.append(line("td", [row.mode === "compact" ? "компактный" : "полный",
          full(row.answers), full(row.bytes), full(row.average), full(row.truncated)]));
      }
      box.append(table);
    }
    box.append(this.el("p", "usage-purpose",
      "Меньший объём ответа — промежуточный показатель. Экономию токенов видно, только если "
      + "сравнить одинаковые задачи на одной модели с выключенным и включённым режимом: "
      + "свежий ввод, запись и чтение кэша, вывод, число запросов и успешность."));
    return box;
  }

  private coverage(slice: UsageReport): HTMLElement {
    const coverage = slice.coverage;
    const box = this.el("details", "usage-coverage");
    box.dataset.state = coverage.state;
    const word = { complete: "полные", partial: "неполные", unknown: "неизвестны" }[coverage.state];
    box.append(this.el("summary", "", `Полнота данных: ${word}`));
    const list = this.el("dl", "");
    const add = (term: string, text: string) => list.append(this.el("dt", "", term), this.el("dd", "", text));
    add("Отчёт построен", new Date(coverage.as_of_ms).toLocaleString("ru"));
    add("Зона времени", slice.tz);
    add("Источники", sourceCounts(coverage));
    for (const source of coverage.sources.filter((item) => item.detail
      || ["rotated", "unavailable", "unlinked"].includes(item.state))) {
      add(`${groupName("agent", source.agent, {})} · ${stateName(source.state)}`,
        source.detail || source.provider_session_id);
    }
    for (const lost of coverage.missing_projects) {
      add(`Не прочитан проект ${slice.names[lost.project_id] ?? lost.project_id}`, lost.reason);
    }
    for (const note of coverage.notes) add("Примечание", note);
    if (coverage.requests_incomplete) {
      add("Запросы", "Для части расхода известны токены, но не число запросов: оно показано как неполное.");
    }
    box.append(list);
    return box;
  }

  private explanation(): HTMLElement {
    const box = this.el("details", "usage-help");
    const list = this.el("dl", "");
    for (const [term, text] of [
      ["Новые токены", "Свежий ввод + запись в кэш + вывод модели. Это главный показатель работы."],
      ["Свежий ввод", "Текст запроса, который не попал в кэш."],
      ["Запись в кэш", "Новый текст разговора: ваши сообщения, файлы и вывод команд. Он сохранён для следующих запросов."],
      ["Вывод модели", "Всё, что модель написала, включая размышления и вызовы инструментов."],
      ["Чтение кэша", "Каждый запрос заново отправляет весь разговор. Он стоит намного дешевле нового ввода, поэтому показан отдельно. Быстрый рост значит, что разговор стал длинным: помогут /compact или новая сессия."],
      ["Полный объём", "Новые токены вместе с чтением кэша."],
      ["Откуда числа", "Из журналов агентов, запущенных в AConsole, вместе с субагентами Claude Code. Запуски вне AConsole и субагенты Codex не входят."],
    ] as const) list.append(this.el("dt", "", term), this.el("dd", "", text));
    box.append(this.el("summary", "", "Что значат эти числа"), list);
    return box;
  }

  private el<K extends keyof HTMLElementTagNameMap>(
    tag: K, name: string, text = "",
  ): HTMLElementTagNameMap[K] {
    const node = this.root.ownerDocument.createElement(tag);
    if (name) node.className = name;
    if (text) node.textContent = text;
    return node;
  }

  private svg(tag: string, attributes: Readonly<Record<string, string | number>>, text = ""): Element {
    const node = this.root.ownerDocument.createElementNS(SVG, tag);
    for (const [name, value] of Object.entries(attributes)) if (value !== "") node.setAttribute(name, String(value));
    if (text) node.textContent = text;
    return node;
  }
}

export type { UsageStep };
