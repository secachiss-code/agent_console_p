/**
 * The Tokens panel: how much work was bought, when, and by whom.
 *
 * The server sends one row per local day, owner, agent and model. Every figure
 * here is a sum of those rows. Re-reading the cache is counted apart: each
 * request sends the whole conversation again, so it is 10–50 times larger than
 * the new text and would hide it in a common total.
 */

export interface UsageRow {
  readonly day: string;
  readonly owner: string;
  readonly agent: string;
  readonly model: string;
  readonly requests: number;
  readonly fresh: number;
  readonly cache_write: number;
  readonly output: number;
  readonly cache_read: number;
}
export interface UsageReport {
  readonly rows: readonly UsageRow[];
  readonly names: Readonly<Record<string, string>>;
  readonly owner: "session" | "project";
  readonly today: string;
}
export type UsageStep = "day" | "month" | "year";
export interface UsageBucket {
  readonly key: string;
  readonly requests: number;
  readonly fresh: number;
  readonly cache_write: number;
  readonly output: number;
  readonly cache_read: number;
}
type Counter = "requests" | "fresh" | "cache_write" | "output" | "cache_read";

const COUNTERS: readonly Counter[] = ["requests", "fresh", "cache_write", "output", "cache_read"];
const STEPS: readonly (readonly [UsageStep, string, string])[] = [
  ["day", "Дни", "последние 30 дней"],
  ["month", "Месяцы", "последние 12 месяцев"],
  ["year", "Годы", "последние 5 лет"],
];
const SERIES = [
  ["fresh", "Новый ввод", "var(--usage-fresh)"],
  ["cache_write", "Запись в кэш", "var(--usage-write)"],
  ["output", "Ответ модели", "var(--usage-output)"],
] as const;
const AGENTS: Readonly<Record<string, string>> = {
  claude: "Claude Code", codex: "Codex", opencode: "OpenCode",
};
const MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
const SVG = "http://www.w3.org/2000/svg";
const WIDTH = 760;
const LEFT = 62;

/** New tokens: what was not in the conversation before. Cache reads are not part of it. */
export const worked = (row: Pick<UsageBucket, "fresh" | "cache_write" | "output">): number =>
  row.fresh + row.cache_write + row.output;

export function compact(value: number): string {
  for (const [size, unit] of [[1e9, "млрд"], [1e6, "млн"], [1e3, "тыс"]] as const) {
    if (value >= size) {
      const scaled = value / size;
      return `${scaled.toLocaleString("ru", { maximumFractionDigits: scaled < 100 ? 1 : 0 })} ${unit}`;
    }
  }
  return value.toLocaleString("ru");
}

const full = (value: number): string => value.toLocaleString("ru");

export function sumUsage(key: string, rows: readonly UsageRow[]): UsageBucket {
  const total = { key, requests: 0, fresh: 0, cache_write: 0, output: 0, cache_read: 0 };
  for (const row of rows) for (const name of COUNTERS) total[name] += row[name];
  return total;
}

/** ``count`` calendar days ending with ``today``, oldest first. */
function days(today: string, count: number): string[] {
  const end = Date.parse(`${today}T00:00:00Z`);
  return Array.from({ length: count }, (_, index) =>
    new Date(end - (count - 1 - index) * 86_400_000).toISOString().slice(0, 10));
}

/** The periods of one chart, oldest first; a period without usage stays as zero. */
export function usageBuckets(report: UsageReport, step: UsageStep): UsageBucket[] {
  const year = Number(report.today.slice(0, 4));
  const month = Number(report.today.slice(5, 7)) - 1;
  const keys = step === "day" ? days(report.today, 30)
    : step === "year" ? Array.from({ length: 5 }, (_, index) => String(year - 4 + index))
      : Array.from({ length: 12 }, (_, index) =>
        new Date(Date.UTC(year, month - 11 + index, 1)).toISOString().slice(0, 7));
  return keys.map((key) => sumUsage(key, report.rows.filter((row) => row.day.startsWith(key))));
}

function periodName(key: string): string {
  const [year, month, day] = key.split("-");
  if (month === undefined) return key;
  const name = MONTHS[Number(month) - 1] ?? month;
  return day === undefined ? `${name} ${year}` : `${Number(day)} ${name}`;
}

/** A round axis maximum: 1, 2 or 5 times a power of ten. */
function ceiling(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((factor) => factor * power).find((limit) => limit >= value) ?? value;
}

export class UsageReportView {
  private step: UsageStep = "day";
  private report: UsageReport | null = null;
  private readonly root: HTMLElement;

  constructor(host: HTMLElement) {
    this.root = host.ownerDocument.createElement("div");
    this.root.className = "usage-view";
    host.append(this.root);
  }

  render(report: UsageReport, scope: string): void {
    this.report = report;
    this.root.dataset.dimension = scope;
    this.draw();
  }

  private draw(): void {
    const report = this.report;
    if (report === null) return;
    const buckets = usageBuckets(report, this.step);
    const first = buckets[0]?.key ?? "";
    const visible = report.rows.filter((row) => row.day.slice(0, first.length) >= first);
    const open = new Set(Array.from(this.root.querySelectorAll("details[open]"), (box) => box.className));
    this.root.replaceChildren(
      this.el("p", "usage-purpose",
        "Сколько новой работы выполнили агенты, когда и на что она ушла. "
        + "Остаток лимитов подписки — внизу левой панели."),
      this.tiles(report), this.steps(),
      this.chart("Новые токены", buckets, SERIES, 190),
      this.chart("Повторное чтение кэша",
        buckets, [["cache_read", "Чтение кэша", "var(--usage-read)"]], 110),
      this.breakdown("По агентам и моделям", visible,
        (row) => `${AGENTS[row.agent] ?? row.agent} · ${row.model}`),
      ...(this.root.dataset.dimension === "session" ? [] : [this.breakdown(
        report.owner === "project" ? "По проектам" : "По сессиям", visible,
        (row) => report.names[row.owner] ?? `Удалённая сессия ${row.owner.slice(-6)}`)]),
      this.table(buckets), this.explanation(),
    );
    this.root.querySelectorAll("details").forEach((box) => { box.open = open.has(box.className); });
  }

  private tiles(report: UsageReport): HTMLElement {
    const box = this.el("div", "usage-tiles");
    const since = (count: number) => {
      const from = days(report.today, count)[0] ?? report.today;
      return sumUsage("", report.rows.filter((row) => row.day >= from));
    };
    const today = since(1);
    const average = (worked(since(8)) - worked(today)) / 7;
    // A week with gaps before the first launch would make any day look like a jump.
    const known = report.rows.some((row) => row.day <= (days(report.today, 8)[0] ?? ""));
    const share = known && average > 0 ? Math.round((worked(today) / average - 1) * 100) : null;
    const trend = share === null ? "" : share === 0 ? "как в среднем за неделю"
      : `${share > 0 ? "▲" : "▼"} ${Math.abs(share)}% к среднему за 7 дней`;
    for (const [title, total, note] of [
      ["Сегодня", today, trend], ["7 дней", since(7), ""], ["30 дней", since(30), ""],
      ["Всё время", sumUsage("", report.rows), ""],
    ] as const) {
      const tile = this.el("div", "usage-tile");
      tile.append(this.el("span", "usage-tile-name", title),
        this.el("strong", "", compact(worked(total))),
        this.el("span", "", `${full(total.requests)} запр. · кэш ${compact(total.cache_read)}`));
      if (note) tile.append(this.el("span", "", note));
      box.append(tile);
    }
    return box;
  }

  private steps(): HTMLElement {
    const box = this.el("div", "usage-steps");
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", "Шаг графика");
    for (const [step, title] of STEPS) {
      const button = this.el("button", "", title);
      button.type = "button";
      button.setAttribute("aria-pressed", String(step === this.step));
      button.addEventListener("click", () => { this.step = step; this.draw(); });
      box.append(button);
    }
    return box;
  }

  private chart(
    title: string, buckets: readonly UsageBucket[],
    series: readonly (readonly [Exclude<Counter, "requests">, string, string])[], height: number,
  ): HTMLElement {
    const figure = this.el("figure", "usage-chart");
    const range = STEPS.find(([step]) => step === this.step)?.[2] ?? "";
    const caption = this.el("figcaption", "", `${title}, ${range}`);
    if (series.length > 1) {
      const legend = this.el("span", "usage-legend");
      for (const [, name, color] of series) {
        const item = this.el("span", "", name);
        item.style.setProperty("--mark", color);
        legend.append(item);
      }
      caption.append(legend);
    }
    const total = (bucket: UsageBucket) => series.reduce((sum, [key]) => sum + bucket[key], 0);
    const top = ceiling(Math.max(0, ...buckets.map(total)));
    const base = height - 22;
    const scale = (base - 10) / top;
    const svg = this.svg("svg", { viewBox: `0 0 ${WIDTH} ${height}`, role: "img",
      "aria-label": `${title}, ${range}. Числа — в таблице ниже.` });
    for (const part of [0, 0.5, 1]) {
      const y = base - part * top * scale;
      svg.append(this.svg("line", { x1: LEFT, x2: WIDTH, y1: y, y2: y, class: "usage-grid" }),
        this.svg("text", { x: LEFT - 8, y: y + 4, "text-anchor": "end" }, compact(part * top)));
    }
    const tip = this.el("div", "usage-tip");
    tip.hidden = true;
    const band = (WIDTH - LEFT) / buckets.length;
    const bar = Math.min(24, band * 0.7);
    const every = Math.ceil(buckets.length / 10);
    buckets.forEach((bucket, index) => {
      const x = LEFT + band * index + (band - bar) / 2;
      let y = base;
      const shown = series.filter(([key]) => bucket[key] * scale >= 0.5);
      shown.forEach(([key, , color], position) => {
        const size = bucket[key] * scale;
        const last = position === shown.length - 1;
        // The gap is taken from the segment above, so the stack keeps its true height.
        const gap = position === 0 || size <= 3 ? 0 : 2;
        const tall = size - gap;
        const round = last ? Math.min(4, tall, bar / 2) : 0;
        svg.append(this.svg("path", { fill: color, d: `M${x} ${y - gap}v${-(tall - round)}`
          + `q0 ${-round} ${round} ${-round}h${bar - 2 * round}q${round} 0 ${round} ${round}`
          + `v${tall - round}z` }));
        y -= size;
      });
      if ((buckets.length - 1 - index) % every === 0) {
        const last = index === buckets.length - 1;
        svg.append(this.svg("text", { x: last ? WIDTH : x + bar / 2, y: height - 5,
          "text-anchor": last ? "end" : "middle" },
          periodName(bucket.key)));
      }
      const hit = this.svg("rect", { x: LEFT + band * index, y: 0, width: band, height: base,
        class: "usage-hit" });
      hit.addEventListener("pointerenter", () => {
        tip.replaceChildren(this.el("strong", "", periodName(bucket.key)),
          ...series.map(([key, name]) => this.el("span", "", `${name}: ${full(bucket[key])}`)),
          this.el("span", "", `Запросов: ${full(bucket.requests)}`));
        tip.style.left = `${Math.min(78, (LEFT + band * index) / WIDTH * 100)}%`;
        tip.hidden = false;
      });
      hit.addEventListener("pointerleave", () => { tip.hidden = true; });
      svg.append(hit);
    });
    const plot = this.el("div", "usage-plot");
    plot.append(svg, tip);
    figure.append(caption, plot);
    return figure;
  }

  private breakdown(
    title: string, rows: readonly UsageRow[], name: (row: UsageRow) => string,
  ): HTMLElement {
    const groups = new Map<string, UsageRow[]>();
    for (const row of rows) groups.set(name(row), [...groups.get(name(row)) ?? [], row]);
    const items = [...groups].map(([key, own]) => sumUsage(key, own))
      .sort((left, right) => worked(right) - worked(left));
    const whole = items.reduce((sum, item) => sum + worked(item), 0);
    const section = this.el("section", "usage-breakdown");
    const range = STEPS.find(([step]) => step === this.step)?.[2] ?? "";
    section.append(this.el("h3", "", `${title}, ${range}`));
    for (const item of items) {
      const part = whole > 0 ? worked(item) / whole * 100 : 0;
      const line = this.el("div", "usage-part");
      const track = this.el("span", "usage-track");
      const fill = this.el("span", "");
      fill.style.width = `${part}%`;
      track.append(fill);
      line.title = `${full(item.requests)} запросов, чтение кэша ${full(item.cache_read)}`;
      line.append(this.el("span", "usage-part-name", item.key), track,
        this.el("span", "usage-part-value",
          `${compact(worked(item))} · ${part.toLocaleString("ru", { maximumFractionDigits: 1 })}%`));
      section.append(line);
    }
    if (items.length === 0) section.append(this.el("p", "", "За этот период расхода нет."));
    return section;
  }

  private table(buckets: readonly UsageBucket[]): HTMLElement {
    const box = this.el("details", "usage-table");
    const table = this.el("table", "");
    const line = (tag: "th" | "td", cells: readonly string[]) => {
      const row = this.el("tr", "");
      row.append(...cells.map((text) => this.el(tag, "", text)));
      return row;
    };
    table.append(line("th", ["Период", "Запросы", "Новый ввод", "Запись в кэш", "Ответ модели",
      "Новые токены", "Чтение кэша"]));
    for (const item of [...buckets].reverse().filter((bucket) => bucket.requests > 0)) {
      table.append(line("td", [periodName(item.key), ...[item.requests, item.fresh,
        item.cache_write, item.output, worked(item), item.cache_read].map(full)]));
    }
    box.append(this.el("summary", "", "Таблица с точными числами"), table);
    return box;
  }

  private explanation(): HTMLElement {
    const box = this.el("details", "usage-help");
    const list = this.el("dl", "");
    for (const [term, text] of [
      ["Новые токены", "Новый ввод + запись в кэш + ответ модели. Это главный показатель работы."],
      ["Новый ввод", "Текст запроса, который не попал в кэш."],
      ["Запись в кэш", "Новый текст разговора: ваши сообщения, файлы и вывод команд. Он сохранён для следующих запросов."],
      ["Ответ модели", "Всё, что модель написала, включая размышления и вызовы инструментов."],
      ["Чтение кэша", "Каждый запрос заново отправляет весь разговор. Он стоит намного дешевле нового ввода, поэтому показан отдельно. Быстрый рост значит, что разговор стал длинным: помогут /compact или новая сессия."],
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
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
    if (text) node.textContent = text;
    return node;
  }
}
