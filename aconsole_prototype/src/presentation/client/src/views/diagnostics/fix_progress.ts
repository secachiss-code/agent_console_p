import type { FixItem } from "../../contracts/finding_fix";
import type { FixBatchView } from "../../contracts/fix_batch";
import { button, el } from "./dom";
import { STAGE_ORDER } from "./fix_words";

/** A part of the batch bar: its states, its word and its colour. */
export interface FixSegment {
  readonly key: string;
  readonly title: string;
  readonly states: readonly string[];
}

/** Green is a confirmed result, amber a decision, blue work going on, red attention. */
export const SEGMENTS: readonly FixSegment[] = [
  { key: "confirmed", title: "Подтверждено", states: ["applied"] },
  { key: "review", title: "Ждут решения", states: ["review"] },
  { key: "checking", title: "Записано, проверяется", states: ["applied_pending_check"] },
  { key: "running", title: "В работе", states: ["running"] },
  { key: "queued", title: "В очереди", states: ["queued"] },
  { key: "attention", title: "Требуют внимания", states: ["failed", "conflict", "applied_unconfirmed"] },
  { key: "dropped", title: "Сняты", states: ["skipped", "discarded", "cancelled"] },
];

/** Still to do: queued, running, waiting for a person and written but not yet checked. */
const OPEN = ["queued", "running", "review", "applied_pending_check"];

/**
 * The bar of one batch: a part per state, with its number; a click shows the
 * tasks of that state over the whole batch. Below it the totals and every
 * running worker with its file and stage.
 */
export class FixProgress {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly bar: HTMLElement;
  private readonly totals: HTMLElement;
  private readonly workers: HTMLElement;

  constructor(doc: Document, private readonly choose: (segment: string) => void) {
    this.doc = doc;
    this.element = el(doc, "div", "fix-progress-block");
    this.bar = el(doc, "div", "fix-bar");
    this.bar.setAttribute("role", "group");
    this.bar.setAttribute("aria-label", "Состояния задач партии");
    this.totals = el(doc, "p", "fix-totals");
    this.workers = el(doc, "ul", "fix-workers");
    this.workers.setAttribute("aria-label", "Исполнители");
    this.element.append(this.bar, this.totals, this.workers);
  }

  show(view: FixBatchView, total: number, chosen: string, running: readonly FixItem[]): void {
    const doc = this.doc;
    const counts = view.counts;
    const size = (segment: FixSegment): number => segment.states.reduce((sum, state) => sum + (counts[state] ?? 0), 0);
    const all = Math.max(1, total, SEGMENTS.reduce((sum, segment) => sum + size(segment), 0));
    this.bar.replaceChildren(...SEGMENTS.filter((segment) => size(segment) > 0).map((segment) => {
      const count = size(segment);
      const part = button(doc, "", () => { this.choose(chosen === segment.key ? "" : segment.key); }, "fix-bar-part");
      part.dataset.segment = segment.key;
      part.style.flexGrow = String(count);
      part.style.flexBasis = `${Math.max(2, (count / all) * 100)}%`;
      part.append(el(doc, "span", "fix-bar-title", segment.title), el(doc, "strong", "", count.toLocaleString("ru")));
      part.setAttribute("aria-pressed", String(chosen === segment.key));
      part.setAttribute("aria-label", `${segment.title}: ${count}. Показать задачи.`);
      return part;
    }));
    const left = OPEN.reduce((sum, state) => sum + (counts[state] ?? 0), 0);
    const decide = counts.review ?? 0;
    this.totals.textContent = [`Завершено ${(total - left).toLocaleString("ru")} из ${total.toLocaleString("ru")}`,
      `Осталось ${left.toLocaleString("ru")}`, decide ? `Из них ждут решения ${decide}` : ""].filter(Boolean).join(" · ");
    const stages = new Map(STAGE_ORDER);
    this.workers.hidden = running.length === 0;
    this.workers.replaceChildren(...running.map((item) => {
      const row = el(doc, "li", "fix-worker");
      row.append(el(doc, "span", "fix-worker-dot"), el(doc, "code", "diag-place", `${item.target.path}:${item.target.line}`),
        el(doc, "span", "", stages.get(item.stage ?? "") ?? item.step ?? "работает"),
        el(doc, "span", "diag-muted", item.profile_id ?? (item.method === "auto" ? "анализатор" : "")));
      return row;
    }));
  }
}
