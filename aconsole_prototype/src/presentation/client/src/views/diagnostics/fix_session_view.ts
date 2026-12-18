import type { FixItem } from "../../contracts/finding_fix";
import type { FixBatchView } from "../../contracts/fix_batch";
import { clock, messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el } from "./dom";
import { FixRetryDialog } from "./fix_retry_dialog";
import { FixTaskView } from "./fix_task_view";
import { APPLIED, BATCH_STATES, ITEM_STATES, METHOD_WORDS, POLICY_WORDS, seconds } from "./fix_words";

const ITEMS = 100;

/**
 * One batch of fixes as a visible work session: what was asked, progress over
 * the fixed number of chosen findings, the controls, the list of tasks and
 * the details of the chosen one (by default the running one).
 */
export class FixSessionView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly head: HTMLElement;
  private readonly progress: HTMLElement;
  private readonly controls: HTMLElement;
  private readonly list: HTMLElement;
  private readonly task: FixTaskView;
  private readonly retry: FixRetryDialog;
  private readonly live: HTMLElement;
  private batchId = "";
  private chosen = "";
  private items: FixItem[] = [];
  private view: FixBatchView | null = null;
  private announced = "";
  private readonly gate = gateKey("fix-session");
  private readonly drawn = new Map<string, string>();

  constructor(doc: Document, private readonly client: WsClient, private readonly back: () => void,
    private readonly say: (text: string) => void) {
    this.doc = doc;
    this.element = el(doc, "section", "fix-session");
    this.element.setAttribute("aria-label", "Сессия исправления");
    this.head = el(doc, "header", "fix-session-head");
    this.progress = el(doc, "div", "fix-session-progress");
    this.controls = el(doc, "div", "fix-session-controls");
    this.list = el(doc, "ol", "fix-session-items");
    this.list.setAttribute("aria-label", "Задачи партии");
    this.task = new FixTaskView(doc, client, (action, item) => { void this.act(action, item); });
    this.retry = new FixRetryDialog(doc, this.element, client, () => { void this.refresh(); });
    this.live = el(doc, "p", "sr-only");
    this.live.setAttribute("aria-live", "polite");
    const body = el(doc, "div", "fix-session-body");
    body.append(this.list, this.task.element);
    this.element.append(this.head, this.progress, this.controls, body, this.live);
  }

  async open(batchId: string): Promise<void> {
    if (batchId !== this.batchId) {
      this.batchId = batchId;
      this.chosen = "";
      this.items = [];
      this.announced = "";
      this.drawn.clear();
    }
    await this.refresh();
  }

  async refresh(): Promise<void> {
    if (!this.batchId) return;
    let view: FixBatchView;
    try {
      view = await this.client.request("fix.batch", { batch_id: this.batchId, offset: 0, limit: ITEMS }) as FixBatchView;
    } catch (error) {
      this.say(messageOf(error));
      return;
    }
    afterPress(this.doc, this.gate, () => {
      this.view = view;
      this.items = [...(view.items ?? [])];
      this.draw(view);
    });
  }

  private draw(view: FixBatchView): void {
    const doc = this.doc;
    const batch = view.batch;
    const total = batch.total ?? this.items.length;
    const running = view.counts.running ?? 0;
    if (this.changed("head", [batch, view.state])) this.head.replaceChildren(button(doc, "‹ Все исправления", this.back, "diag-back"),
      el(doc, "h3", "", batch.title || "Исправления"),
      el(doc, "p", "diag-muted", [BATCH_STATES[view.state] ?? view.state,
        METHOD_WORDS[batch.method] ?? batch.method,
        batch.profile_id ? `${batch.profile_id}${batch.model ? ` · ${batch.model}` : ""}` : "",
        (batch.parallel ?? 1) > 1 ? `параллельно до ${batch.parallel}` : "",
        POLICY_WORDS[batch.apply ?? ""] ?? "", `начато ${clock(batch.created_at_ms)}`,
        batch.finished_at_ms ? `длилось ${seconds(batch.finished_at_ms - batch.created_at_ms)}` : "",
      ].filter(Boolean).join(" · ")));
    const bar = el(doc, "progress", "fix-progress");
    bar.max = Math.max(1, total);
    bar.value = view.processed;
    bar.setAttribute("aria-label", `Обработано ${view.processed} из ${total}`);
    const counts = view.counts;
    const applied = APPLIED.reduce((sum, state) => sum + (counts[state] ?? 0), 0);
    const facts = [`Обработано ${view.processed} из ${total}`, running ? `сейчас работают ${running}` : "",
      applied ? `применено ${applied}` : "",
      view.confirmed ? `подтверждено ${view.confirmed}` : "", counts.review ? `ждут решения ${counts.review}` : "",
      counts.failed ? `не удалось ${counts.failed}` : "", counts.conflict ? `конфликтов ${counts.conflict}` : "",
      counts.skipped ? `уже не было ${counts.skipped}` : "", counts.queued ? `в очереди ${counts.queued}` : ""];
    const tokens = view.tokens;
    if (this.changed("progress", [view.processed, counts, view.confirmed, tokens])) {
      const parts: HTMLElement[] = [bar, el(doc, "p", "fix-progress-facts", facts.filter(Boolean).join(" · "))];
      if (tokens && (tokens.runs ?? 0) > 0) {
        parts.push(el(doc, "p", "diag-muted", `Токены: новые ${(tokens.fresh_in ?? 0).toLocaleString("ru")}, ` +
          `из кэша ${(tokens.cache_read ?? 0).toLocaleString("ru")}, выход ${(tokens.output ?? 0).toLocaleString("ru")}` +
          `${tokens.cost_usd ? ` · $${tokens.cost_usd.toFixed(3)}` : ""}`));
      }
      this.progress.replaceChildren(...parts);
    }
    this.drawControls(view);
    this.drawList();
    const current = this.items.find((item) => item.fix_id === this.chosen)
      ?? view.current ?? this.items.find((item) => item.state === "review") ?? this.items[0] ?? null;
    this.task.show(current, view.tokens);
    const text = `${BATCH_STATES[view.state] ?? view.state}: обработано ${view.processed} из ${total}.`;
    if (["review", "done", "stopped", "paused"].includes(view.state) && text !== this.announced) {
      this.announced = text;
      this.live.textContent = text;
    }
  }

  /** True once per new value of ``what``: a part is drawn again only when it changed. */
  private changed(part: string, what: unknown): boolean {
    const key = JSON.stringify(what);
    if (this.drawn.get(part) === key) return false;
    this.drawn.set(part, key);
    return true;
  }

  private drawControls(view: FixBatchView): void {
    const doc = this.doc;
    const c = view.counts;
    if (!this.changed("controls", [view.state, c.failed, c.cancelled, c.conflict])) return;
    const buttons: HTMLElement[] = [];
    const control = (label: string, action: string): HTMLButtonElement => button(doc, label, () => {
      void this.client.request("fix.control", { action, batch_id: this.batchId }).then(
        () => this.refresh(), (error: unknown) => { this.say(messageOf(error)); });
    });
    if (view.state === "running") buttons.push(control("Пауза", "pause"));
    if (view.state === "paused") buttons.push(control("Продолжить", "resume"));
    if (view.state === "running" || view.state === "paused") buttons.push(control("Остановить", "stop"));
    if ((view.counts.failed ?? 0) + (view.counts.cancelled ?? 0) + (view.counts.conflict ?? 0) > 0
      && view.state !== "running") {
      buttons.push(control("Повторить неудачные", "retry"));
    }
    this.controls.replaceChildren(...buttons);
  }

  private drawList(): void {
    const doc = this.doc;
    if (!this.changed("list", [this.chosen, this.view?.next_offset,
      this.items.map((item) => `${item.fix_id}:${item.state}`)])) return;
    const focused = doc.activeElement instanceof HTMLElement && this.list.contains(doc.activeElement)
      ? doc.activeElement.dataset.key : undefined;
    this.list.replaceChildren(...this.items.map((item) => {
      const row = el(doc, "li", "fix-session-item");
      row.dataset.state = item.state;
      const pick = button(doc, "", () => {
        this.chosen = item.fix_id;
        if (this.view) this.draw(this.view);
      }, "fix-session-pick");
      pick.dataset.key = item.fix_id;
      pick.append(el(doc, "span", "fix-state-dot"), el(doc, "code", "diag-place", `${item.target.path}:${item.target.line}`),
        el(doc, "span", "fix-state-word", ITEM_STATES[item.state] ?? item.state));
      pick.setAttribute("aria-label", `${item.target.rule} ${item.target.path}:${item.target.line}: ` +
        `${ITEM_STATES[item.state] ?? item.state}`);
      if (item.fix_id === this.chosen) pick.setAttribute("aria-current", "true");
      row.append(pick);
      return row;
    }));
    if (this.view?.next_offset) this.list.append(el(doc, "li", "diag-muted", `Показаны первые ${this.items.length}.`));
    if (focused) this.list.querySelector<HTMLElement>(`[data-key="${CSS.escape(focused)}"]`)?.focus();
  }

  private async act(action: string, item: FixItem): Promise<void> {
    if (action === "retry") {
      await this.retry.open(item);
      return;
    }
    try {
      if (action === "apply" || action === "discard") {
        await this.client.request(`fix.${action}`, { fix_id: item.fix_id });
      } else {
        await this.client.request("fix.control", { action, fix_id: item.fix_id });
      }
    } catch (error) {
      this.say(messageOf(error));
    }
    await this.refresh();
  }
}
