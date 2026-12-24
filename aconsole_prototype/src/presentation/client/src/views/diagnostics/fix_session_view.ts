import type { FixItem } from "../../contracts/finding_fix";
import type { FixBatchView } from "../../contracts/fix_batch";
import { clock, messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el } from "./dom";
import { FixProgress, SEGMENTS } from "./fix_progress";
import { FixRetryDialog } from "./fix_retry_dialog";
import { FixTaskView } from "./fix_task_view";
import { APPLIED, BATCH_STATES, ITEM_STATES, METHOD_WORDS, POLICY_WORDS, seconds } from "./fix_words";

const ITEMS = 200;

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
  private readonly bar: FixProgress;
  private readonly listTitle: HTMLElement;
  private segment: string | null = null;
  private running: FixItem[] = [];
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
    private readonly say: (text: string) => void,
    private readonly origin: (batch: string) => (() => void) | null = () => null) {
    this.doc = doc;
    this.element = el(doc, "section", "fix-session");
    this.element.setAttribute("aria-label", "Сессия исправления");
    this.head = el(doc, "header", "fix-session-head");
    this.progress = el(doc, "div", "fix-session-progress");
    this.bar = new FixProgress(doc, (segment) => {
      this.segment = segment;
      this.chosen = "";
      void this.refresh();
    });
    this.listTitle = el(doc, "h4", "fix-list-title");
    this.controls = el(doc, "div", "fix-session-controls");
    this.list = el(doc, "ol", "fix-session-items");
    this.list.setAttribute("aria-label", "Задачи партии");
    this.task = new FixTaskView(doc, client, (action, item) => { void this.act(action, item); });
    this.retry = new FixRetryDialog(doc, this.element, client, () => { void this.refresh(); });
    this.live = el(doc, "p", "sr-only");
    this.live.setAttribute("aria-live", "polite");
    const body = el(doc, "div", "fix-session-body");
    const side = el(doc, "div", "fix-session-side");
    side.append(this.listTitle, this.list);
    body.append(side, this.task.element);
    const top = el(doc, "div", "fix-session-top");
    top.append(this.head, this.controls);
    this.element.append(top, this.bar.element, this.progress, body, this.live);
  }

  async open(batchId: string): Promise<void> {
    if (batchId !== this.batchId) {
      this.batchId = batchId;
      this.chosen = "";
      this.items = [];
      this.announced = "";
      this.segment = null;
      this.drawn.clear();
    }
    await this.refresh();
  }

  async refresh(): Promise<void> {
    if (!this.batchId) return;
    let view: FixBatchView;
    let running: FixBatchView;
    const page = (states: readonly string[], limit: number): Promise<FixBatchView> => this.client.request("fix.batch",
      { batch_id: this.batchId, offset: 0, limit, states: [...states] }) as Promise<FixBatchView>;
    try {
      running = await page(["running"], 20);
      // At first the decisions waiting for a person are shown, when there are any.
      this.segment ??= (running.counts.review ?? 0) > 0 ? "review" : "";
      const segment = SEGMENTS.find((item) => item.key === this.segment);
      view = await page(segment?.states ?? [], ITEMS);
    } catch (error) {
      this.say(messageOf(error));
      return;
    }
    afterPress(this.doc, this.gate, () => {
      this.view = view;
      this.items = [...(view.items ?? [])];
      this.running = [...(running.items ?? [])];
      this.draw(view);
    });
  }

  private draw(view: FixBatchView): void {
    const doc = this.doc;
    const batch = view.batch;
    const total = batch.total ?? this.items.length;
    const now = view.current ?? this.running[0];
    const doing = now ? `${now.stage === "verify" || now.stage === "confirm" ? "Проверяем" : "Исправляем"} ` +
      `${now.target.path} · ${now.target.extension_id} ${now.target.rule}` : BATCH_STATES[view.state] ?? view.state;
    const toOrigin = this.origin(batch.batch_id);
    if (this.changed("head", [batch, view.state, doing, toOrigin !== null])) this.head.replaceChildren(
      this.nav(toOrigin), 
      el(doc, "h3", "", doing), el(doc, "p", "fix-batch-name", batch.title || "Исправления"),
      el(doc, "p", "diag-muted", [BATCH_STATES[view.state] ?? view.state,
        METHOD_WORDS[batch.method] ?? batch.method,
        batch.profile_id ? `${batch.profile_id}${batch.model ? ` · ${batch.model}` : ""}` : "",
        POLICY_WORDS[batch.apply ?? ""] ?? "", `начато ${clock(batch.created_at_ms)}`,
        batch.finished_at_ms ? `длилось ${seconds(batch.finished_at_ms - batch.created_at_ms)}` : "",
      ].filter(Boolean).join(" · ")));
    const counts = view.counts;
    const tokens = view.tokens;
    this.bar.show(view, total, this.segment ?? "", this.running);
    const segment = SEGMENTS.find((item) => item.key === this.segment);
    this.listTitle.textContent = segment ? `${segment.title} · ${segment.states.reduce((sum, state) => sum + (counts[state] ?? 0), 0)}`
      : "Все задачи";
    if (this.changed("progress", [tokens])) {
      const parts: HTMLElement[] = [];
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

  private nav(toOrigin: (() => void) | null): HTMLElement {
    const doc = this.doc;
    const row = el(doc, "div", "fix-nav");
    row.append(button(doc, "‹ Все исправления", this.back, "diag-back"));
    if (toOrigin) row.append(button(doc, "‹ К исходной выборке", toOrigin, "diag-back"));
    return row;
  }

  /** The next task waiting for a decision after the chosen one; the list switches to them if needed. */
  private nextDecision(): void {
    const waiting = this.items.filter((item) => item.state === "review");
    if (this.segment !== "review" || !waiting.length) {
      this.segment = "review";
      this.chosen = "";
      void this.refresh();
      return;
    }
    const at = waiting.findIndex((item) => item.fix_id === this.chosen);
    this.chosen = (waiting[(at + 1) % waiting.length] ?? waiting[0])!.fix_id;
    if (this.view) this.draw(this.view);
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
    if (!this.changed("controls", [view.state, c.failed, c.cancelled, c.conflict, c.review])) return;
    const buttons: HTMLElement[] = [];
    if (c.review) buttons.push(button(doc, `Следующее решение · ${c.review} →`, () => { this.nextDecision(); }, "diag-primary"));
    const control = (label: string, action: string): HTMLButtonElement => button(doc, label, () => {
      void this.client.request("fix.control", { action, batch_id: this.batchId }).then(
        () => this.refresh(), (error: unknown) => { this.say(messageOf(error)); });
    });
    if (view.state === "running") buttons.push(control("Пауза", "pause"));
    if (view.state === "paused") buttons.push(control("Продолжить", "resume"));
    if (view.state === "running" || view.state === "paused") buttons.push(control("Стоп", "stop"));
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
