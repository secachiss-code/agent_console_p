import { compact, periodName, requests, tokens, type UsageCounters, type UsageInterval } from "./usage_report_model";
import type { UsageActions, UsageViewState } from "./usage_report_view";

type Series = readonly (readonly [Exclude<keyof UsageCounters, "known" | "requests_incomplete"
  | "cache_read_pct" | "cost_usd_est">, string, string])[];

const NEW_SERIES: Series = [
  ["fresh", "Свежий ввод", "var(--usage-fresh)"],
  ["cache_write", "Запись в кэш", "var(--usage-write)"],
  ["output", "Вывод модели", "var(--usage-output)"],
];
const READ_SERIES: Series = [["cache_read", "Чтение кэша", "var(--usage-read)"]];
const SVG = "http://www.w3.org/2000/svg";
const WIDTH = 760;

/** A round axis maximum: 1, 2 or 5 times a power of ten. */
function ceiling(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 5, 10].map((factor) => factor * power).find((limit) => limit >= value) ?? value;
}

/** Both plots cover the full period with the same set of selectable intervals. */
export class UsageCharts {
  constructor(private readonly doc: Document, private readonly actions: UsageActions) {}

  render(state: UsageViewState): HTMLElement {
    const box = this.el("section", "usage-charts");
    box.append(this.chart("Новые токены", state, NEW_SERIES, 188),
      this.chart("Чтение кэша", state, READ_SERIES, 106));
    return box;
  }

  private chart(title: string, state: UsageViewState, series: Series, height: number): HTMLElement {
    const buckets = state.base.series;
    const figure = this.el("figure", "usage-chart");
    const { from, to } = state.base.period;
    const caption = this.el("figcaption", "", `${title} · ${from} — ${to}`);
    const legend = this.el("span", "usage-legend");
    for (const [key, name, color] of series) {
      const item = this.el("span", "", name);
      item.style.setProperty("--mark", color);
      const { summary, coverage } = state.base;
      const value = this.el("strong", "", tokens(summary[key], summary, coverage));
      value.title = tokens(summary[key], summary, coverage, false);
      item.append(value);
      legend.append(item);
    }
    caption.append(legend);
    const total = (bucket: UsageInterval) => bucket.known ? series.reduce((sum, [key]) => sum + bucket[key], 0) : 0;
    const top = ceiling(Math.max(0, ...buckets.map(total)));
    const base = height - 24;
    const scale = (base - 12) / top;
    const svg = this.svg("svg", { width: "100%", height, role: "group",
      "aria-label": `${title}. Стрелками выбирается период, Enter выделяет его.` });
    // Only the marks scale horizontally. Text always uses the panel's normal font size.
    const bars = this.svg("svg", { width: "100%", height: base, viewBox: `0 0 ${WIDTH} ${base}`,
      preserveAspectRatio: "none", "aria-hidden": "true" });
    for (const part of [0, 0.5, 1]) {
      const y = base - part * top * scale;
      svg.append(this.svg("line", { x1: 0, x2: "100%", y1: y, y2: y, class: "usage-grid" }),
        this.svg("text", { x: -8, y: y + 4, "text-anchor": "end" }, compact(part * top)));
    }
    svg.append(bars);
    const tip = this.el("div", "usage-tip");
    tip.hidden = true;
    const band = WIDTH / Math.max(1, buckets.length);
    const bar = Math.min(27, band * 0.68);
    const every = Math.max(1, Math.ceil(buckets.length / 10));
    const active = buckets.findIndex((bucket) => state.selected === bucket.key);
    const chartId = series[0]?.[0] ?? "chart";
    buckets.forEach((bucket, index) => {
      const x = band * index + (band - bar) / 2;
      const center = (index + 0.5) * 100 / buckets.length;
      const picked = state.selected === bucket.key;
      const dim = state.selected !== null && !picked;
      let y = base;
      if (!bucket.known) {
        bars.append(this.svg("text", { x: x + bar / 2, y: base - 5, "text-anchor": "middle" }, "×"));
      }
      const shown = !bucket.known ? [] : series.filter(([key]) => bucket[key] * scale >= 0.5);
      shown.forEach(([key, , color], position) => {
        const size = bucket[key] * scale;
        const last = position === shown.length - 1;
        // The gap is taken from the segment above, so the stack keeps its true height.
        const gap = position === 0 || size <= 3 ? 0 : 2;
        const tall = size - gap;
        const round = last ? Math.min(4, tall, bar / 2) : 0;
        bars.append(this.svg("path", { fill: color, class: dim ? "usage-dim" : "",
          d: `M${x} ${y - gap}v${-(tall - round)}`
            + `q0 ${-round} ${round} ${-round}h${bar - 2 * round}q${round} 0 ${round} ${round}`
            + `v${tall - round}z` }));
        y -= size;
      });
      const distance = buckets.length - 1 - index;
      if (distance % every === 0) {
        const tick = distance / every;
        const density = tick % 4 === 0 ? "major" : tick % 2 === 0 ? "medium" : "minor";
        const end = distance === 0 && buckets.length > 1;
        svg.append(this.svg("text", { x: end ? "100%" : `${center}%`, y: height - 5,
          "text-anchor": end ? "end" : "middle", class: `usage-date usage-date-${density}` },
          bucket.key.length === 10 ? periodName(bucket.key).replace(/ \d{4}$/, "") : periodName(bucket.key)));
      }
      const values = !bucket.known ? ["Нет данных"] : [...series.map(([key, name]) => `${name}: ${tokens(bucket[key], bucket, state.base.coverage, false)}`),
        `Запросов: ${requests(bucket)}`];
      const hit = this.svg("rect", { x: `${index * 100 / buckets.length}%`, y: 0, width: `${100 / buckets.length}%`, height: base,
        class: picked ? "usage-hit usage-picked" : "usage-hit", tabindex: index === Math.max(0, active) ? 0 : -1, role: "button",
        "aria-pressed": String(picked), "data-focus-key": `bar:${chartId}:${bucket.key}`,
        "aria-label": `${periodName(bucket.key)}. ${values.join(". ")}` });
      const show = () => {
        tip.replaceChildren(this.el("strong", "", periodName(bucket.key)),
          ...values.map((text) => this.el("span", "", text)));
        tip.style.left = `clamp(0px, calc(${center}% - 7rem), max(0px, 100% - 14rem))`;
        tip.hidden = false;
      };
      const pick = () => { this.actions.select(picked ? null : bucket.key); };
      hit.addEventListener("pointerenter", show);
      hit.addEventListener("focus", () => {
        svg.querySelector('[tabindex="0"]')?.setAttribute("tabindex", "-1");
        hit.setAttribute("tabindex", "0");
        show();
      });
      hit.addEventListener("pointerleave", () => { tip.hidden = true; });
      hit.addEventListener("blur", () => { tip.hidden = true; });
      hit.addEventListener("click", pick);
      hit.addEventListener("keydown", (event) => {
        const key = (event as KeyboardEvent).key;
        if (key === "Escape") tip.hidden = true;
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

  private el<K extends keyof HTMLElementTagNameMap>(
    tag: K, name: string, text = "",
  ): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (name) node.className = name;
    if (text) node.textContent = text;
    return node;
  }

  private svg(tag: string, attributes: Readonly<Record<string, string | number>>, text = ""): Element {
    const node = this.doc.createElementNS(SVG, tag);
    for (const [name, value] of Object.entries(attributes)) if (value !== "") node.setAttribute(name, String(value));
    if (text) node.textContent = text;
    return node;
  }
}
