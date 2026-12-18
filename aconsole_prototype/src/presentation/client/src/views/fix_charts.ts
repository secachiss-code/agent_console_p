import type { FixItem, FixQueue, TrendPoint } from "../contracts/finding_fix";

/** Stage ids, titles and what happens there; ``safe`` is the extension's fix without tokens. */
export const STAGES: readonly (readonly [string, string, string])[] = [
  ["check", "Проверка", "Замечание ещё есть в свежем отчёте анализатора"],
  ["safe", "Автоисправление", "Безопасное исправление самого расширения, без токенов"],
  ["copy", "Копия", "Копия проиндексированных файлов во временном каталоге"],
  ["model", "Модель", "Новая сессия CLI правит копию"],
  ["verify", "Перепроверка", "Анализатор проверяет копию: замечание ушло, новых ошибок нет"],
  ["apply", "Применение", "Изменение переносится в проект, если файлы там не менялись"],
];
/** Outcomes in reading order; each one is drawn and named, never shown by colour alone. */
const OUTCOMES: readonly (readonly [string, string])[] = [
  ["applied", "исправлено"], ["review", "ждёт решения"], ["failed", "не удалось"],
  ["skipped", "уже не было"], ["cancelled", "остановлено"], ["discarded", "отклонено"],
  ["running", "выполняется"], ["queued", "в очереди"],
];
const SVG = "http://www.w3.org/2000/svg";

/** The overview above the history: now, outcomes, trend, rules, time per stage. */
export function fixOverview(doc: Document, queue: FixQueue): HTMLElement {
  const host = el(doc, "section", "fix-overview");
  host.setAttribute("aria-label", "Ход исправлений");
  const current = queue.items.find((item) => item.state === "running");
  host.append(current ? nowCard(doc, current) : idleCard(doc, queue));
  const grid = el(doc, "div", "fix-charts");
  grid.append(outcomes(doc, queue), trend(doc, queue.trend ?? []), rules(doc, queue.items),
    stageTimes(doc, queue.items));
  host.append(grid);
  return host;
}

/** What the running fix does: finding, stages as a growing timeline, the agent's last actions. */
function nowCard(doc: Document, item: FixItem): HTMLElement {
  const card = el(doc, "div", "fix-now");
  card.append(text(doc, "h4", "Сейчас"),
    text(doc, "p", `${item.target.rule} · ${item.target.path}:${item.target.line}`),
    text(doc, "p", item.target.message, "fix-now-message"));
  card.append(timeline(doc, item, Date.now()));
  card.append(text(doc, "p", item.step || "начинается", "fix-now-step"));
  const activity = item.activity ?? [];
  if (activity.length) {
    const feed = el(doc, "ol", "fix-feed");
    feed.setAttribute("aria-label", "Последние действия агента");
    feed.append(...activity.map((line) => text(doc, "li", line)));
    card.append(feed);
  } else if (item.stage === "model") {
    card.append(text(doc, "p", "Агент ещё ничего не сообщил.", "fix-muted"));
  }
  return card;
}

function idleCard(doc: Document, queue: FixQueue): HTMLElement {
  const card = el(doc, "div", "fix-now");
  const waiting = queue.counts["queued"] ?? 0;
  card.append(text(doc, "h4", "Сейчас"), text(doc, "p", waiting
    ? `Пауза: в очереди ${waiting}.` : "Ничего не выполняется. Выберите замечания и способ исправления."));
  return card;
}

/** One bar per fix, a segment per stage, as long as the stage took; the present one grows. */
export function timeline(doc: Document, item: FixItem, now: number): HTMLElement {
  const spent: Record<string, number> = { ...(item.stages ?? {}) };
  if (item.stage && item.stage_at_ms) {
    spent[item.stage] = (spent[item.stage] ?? 0) + Math.max(0, now - item.stage_at_ms);
  }
  const total = Object.values(spent).reduce((sum, value) => sum + value, 0);
  const bar = el(doc, "div", "fix-timeline");
  bar.setAttribute("role", "img");
  const parts: string[] = [];
  for (const [id, title, hint] of STAGES) {
    const ms = spent[id];
    if (ms === undefined) continue;
    const piece = el(doc, "span");
    piece.dataset.stage = id;
    if (id === item.stage && item.state === "running") piece.dataset.now = "true";
    piece.style.flexGrow = String(Math.max(ms, total / 40));
    piece.title = `${title}: ${duration(ms)} — ${hint}`;
    piece.textContent = `${title} ${duration(ms)}`;
    bar.append(piece);
    parts.push(`${title} ${duration(ms)}`);
  }
  bar.setAttribute("aria-label", parts.join(", ") || "ещё не начато");
  if (!parts.length) bar.append(text(doc, "span", "ещё не начато", "fix-muted"));
  return bar;
}

/** A single stacked bar of outcomes with every part named and counted below. */
function outcomes(doc: Document, queue: FixQueue): HTMLElement {
  const box = panel(doc, "Итоги", queue.batch_total
    ? `текущая пачка: готово ${queue.batch_done ?? 0} из ${queue.batch_total}` : `всего ${queue.total}`);
  const counts = queue.counts;
  const total = OUTCOMES.reduce((sum, [id]) => sum + (counts[id] ?? 0), 0);
  const bar = el(doc, "div", "fix-stack");
  const legend = el(doc, "ul", "fix-legend");
  for (const [id, title] of OUTCOMES) {
    const count = counts[id] ?? 0;
    if (!count) continue;
    const part = el(doc, "span");
    part.dataset.outcome = id;
    part.style.flexGrow = String(count);
    part.title = `${title}: ${count}`;
    bar.append(part);
    const row = el(doc, "li");
    row.dataset.outcome = id;
    row.textContent = `${title} ${count}`;
    legend.append(row);
  }
  box.append(total ? bar : text(doc, "p", "Исправлений ещё не было.", "fix-muted"), legend);
  return box;
}

/** Errors and warnings over time: two small charts, each on its own scale. */
function trend(doc: Document, points: readonly TrendPoint[]): HTMLElement {
  const box = panel(doc, "Замечания проекта", points.length > 1
    ? `с ${clockOf(points[0]!.at_ms)} по ${clockOf(points[points.length - 1]!.at_ms)}`
    : "замер — до и после исправлений");
  if (points.length < 2) {
    box.append(text(doc, "p", points.length ? `Пока один замер: ошибок ${points[0]!.errors}, ` +
      `предупреждений ${points[0]!.warnings}.` : "Замеров ещё нет.", "fix-muted"));
    return box;
  }
  box.append(spark(doc, points, "errors", "Ошибки"), spark(doc, points, "warnings", "Предупреждения"));
  return box;
}

function spark(doc: Document, points: readonly TrendPoint[], key: "errors" | "warnings", title: string): HTMLElement {
  const wrap = el(doc, "figure", "fix-spark");
  wrap.dataset.series = key;
  const values = points.map((point) => point[key]);
  const first = values[0]!;
  const last = values[values.length - 1]!;
  const high = Math.max(...values, 1);
  const width = 240;
  const height = 48;
  const x = (index: number): number => 4 + index * (width - 8) / Math.max(1, values.length - 1);
  const y = (value: number): number => height - 4 - value * (height - 8) / high;
  const svg = doc.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${title}: было ${first}, стало ${last}`);
  const base = doc.createElementNS(SVG, "line");
  for (const [name, value] of [["x1", 4], ["x2", width - 4], ["y1", height - 4], ["y2", height - 4]] as const) {
    base.setAttribute(name, String(value));
  }
  base.setAttribute("class", "fix-spark-base");
  const line = doc.createElementNS(SVG, "polyline");
  line.setAttribute("points", values.map((value, index) => `${x(index)},${y(value)}`).join(" "));
  line.setAttribute("class", "fix-spark-line");
  svg.append(base, line);
  values.forEach((value, index) => {
    const dot = doc.createElementNS(SVG, "circle");
    dot.setAttribute("cx", String(x(index)));
    dot.setAttribute("cy", String(y(value)));
    dot.setAttribute("r", index === values.length - 1 ? "4" : "6");
    dot.setAttribute("class", index === values.length - 1 ? "fix-spark-end" : "fix-spark-hit");
    const tip = doc.createElementNS(SVG, "title");
    tip.textContent = `${clockOf(points[index]!.at_ms)} — ${title.toLowerCase()}: ${value}`;
    dot.append(tip);
    svg.append(dot);
  });
  const delta = last - first;
  const caption = el(doc, "figcaption");
  caption.append(text(doc, "strong", `${title} ${last}`),
    text(doc, "span", delta === 0 ? " без изменений" : ` ${delta < 0 ? "−" : "+"}${Math.abs(delta)} с ${first}`));
  wrap.append(caption, svg);
  return wrap;
}

/** Which rules were fixed: a bar per rule, the fixed part filled, the rest outlined. */
function rules(doc: Document, items: readonly FixItem[]): HTMLElement {
  const box = panel(doc, "По правилам", "исправлено / всего");
  const table = new Map<string, { all: number; fixed: number }>();
  for (const item of items) {
    const row = table.get(item.target.rule) ?? { all: 0, fixed: 0 };
    row.all += 1;
    if (item.state === "applied" || item.state === "skipped") row.fixed += 1;
    table.set(item.target.rule, row);
  }
  const top = [...table.entries()].sort((a, b) => b[1].all - a[1].all).slice(0, 8);
  const high = Math.max(1, ...top.map(([, row]) => row.all));
  const list = el(doc, "ul", "fix-bars");
  for (const [rule, row] of top) {
    const line = el(doc, "li");
    const track = el(doc, "span", "fix-bar-track");
    track.style.width = `${(row.all / high) * 100}%`;
    const done = el(doc, "span", "fix-bar-done");
    done.style.width = `${(row.fixed / row.all) * 100}%`;
    track.append(done);
    track.title = `${rule}: исправлено или ушло ${row.fixed} из ${row.all}`;
    line.append(text(doc, "code", rule), track, text(doc, "span", `${row.fixed}/${row.all}`));
    list.append(line);
  }
  box.append(top.length ? list : text(doc, "p", "Нет данных.", "fix-muted"));
  return box;
}

/** Where the time goes: the average length of every stage over the finished fixes. */
function stageTimes(doc: Document, items: readonly FixItem[]): HTMLElement {
  const finished = items.filter((item) => item.finished_at_ms && Object.keys(item.stages ?? {}).length);
  const tokens = items.reduce((sum, item) => sum + (item.tokens_in ?? 0) + (item.tokens_out ?? 0), 0);
  const cost = items.reduce((sum, item) => sum + (item.cost_usd ?? 0), 0);
  const box = panel(doc, "Время по этапам", `среднее по ${finished.length} · токенов ${tokens}` +
    (cost ? ` · $${cost.toFixed(2)}` : ""));
  const averages = STAGES.map(([id, title]) => {
    const passed = finished.map((item) => item.stages?.[id]).filter((ms): ms is number => ms !== undefined);
    return [id, title, passed.length ? passed.reduce((a, b) => a + b, 0) / passed.length : 0] as const;
  }).filter(([, , ms]) => ms > 0);
  const high = Math.max(1, ...averages.map(([, , ms]) => ms));
  const list = el(doc, "ul", "fix-bars");
  for (const [id, title, ms] of averages) {
    const line = el(doc, "li");
    const track = el(doc, "span", "fix-bar-track");
    track.dataset.stage = id;
    track.style.width = `${(ms / high) * 100}%`;
    track.title = `${title}: в среднем ${duration(ms)}`;
    const fill = el(doc, "span", "fix-bar-done");
    fill.style.width = "100%";
    track.append(fill);
    line.append(text(doc, "span", title), track, text(doc, "span", duration(ms)));
    list.append(line);
  }
  box.append(averages.length ? list : text(doc, "p", "Ещё нет завершённых исправлений с замером.", "fix-muted"));
  return box;
}

function panel(doc: Document, title: string, note: string): HTMLElement {
  const box = el(doc, "div", "fix-panel");
  box.append(text(doc, "h4", title), text(doc, "p", note, "fix-muted"));
  return box;
}

export function duration(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return seconds < 60 ? `${seconds} с` : `${Math.floor(seconds / 60)} мин ${seconds % 60} с`;
}

function clockOf(ms: number): string {
  return new Date(ms).toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" });
}

function text<K extends keyof HTMLElementTagNameMap>(doc: Document, tag: K, value: string, className?: string): HTMLElementTagNameMap[K] {
  const node = el(doc, tag, className);
  node.textContent = value;
  return node;
}

function el<K extends keyof HTMLElementTagNameMap>(doc: Document, tag: K, className?: string): HTMLElementTagNameMap[K] {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  return node;
}
