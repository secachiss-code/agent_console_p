import type { FixBatches, FixBatchView } from "../../contracts/fix_batch";
import type { DiagnosticsStore } from "../../store/diagnostics_store";
import { clock, messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { afterPress, gateKey } from "../../ui/press_gate";
import { button, el } from "./dom";
import { FixSessionView } from "./fix_session_view";
import { BATCH_STATES, METHOD_WORDS } from "./fix_words";

/**
 * «Исправления»: the batch at work (running, paused or waiting for decisions)
 * opens at once; «‹ Все исправления» lists every batch, newest first.
 */
export class FixesSection {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly list: HTMLElement;
  private readonly note: HTMLElement;
  private readonly session: FixSessionView;
  private batches: readonly FixBatchView[] = [];
  private request = 0;
  private readonly gate = gateKey("fix-batches");
  private listed = "";
  /** Set once a person went back to the list: the active batch no longer opens by itself. */
  private browsing = false;

  constructor(doc: Document, private readonly client: WsClient, private readonly store: DiagnosticsStore,
    say: (text: string) => void, private readonly changed: (batches: readonly FixBatchView[]) => void) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-fixes");
    this.element.setAttribute("aria-label", "Исправления");
    this.note = el(doc, "p", "diag-muted");
    this.list = el(doc, "ul", "fix-batch-list");
    this.list.setAttribute("aria-label", "Партии исправлений");
    this.session = new FixSessionView(doc, client, () => {
      this.browsing = true;
      store.openBatch(null);
    }, say, (batch) => store.origin?.batch === batch ? () => { store.backToOrigin(); } : null);
    this.element.append(this.note, this.list, this.session.element);
  }

  get all(): readonly FixBatchView[] {
    return this.batches;
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    try {
      const answer = await this.client.request("fix.batch", { batch_id: "" }) as FixBatches;
      if (request !== this.request) return;
      this.batches = answer.items;
      this.changed(this.batches);
    } catch (error) {
      if (request === this.request) this.note.textContent = messageOf(error);
      return;
    }
    if (this.store.section !== "fixes") return;
    if (this.store.batch === null && !this.browsing) {
      const active = this.batches.find((view) => ["running", "paused", "review"].includes(view.state));
      if (active) this.store.batch = active.batch.batch_id;
    }
    const chosen = this.store.batch;
    this.list.hidden = chosen !== null;
    this.session.element.hidden = chosen === null;
    if (chosen !== null) {
      await this.session.open(chosen);
      return;
    }
    const key = JSON.stringify(this.batches.map((view) => [view.batch.batch_id, view.state, view.processed]));
    if (key === this.listed) return;
    afterPress(this.doc, this.gate, () => {
      this.listed = key;
      this.note.textContent = this.batches.length ? "" :
        "Исправлений ещё не было. Выберите замечания в «Проблемах» и нажмите «Исправить».";
      this.list.replaceChildren(...this.batches.map((view) => this.row(view)));
    });
  }

  private row(view: FixBatchView): HTMLElement {
    const doc = this.doc;
    const batch = view.batch;
    const total = batch.total ?? 0;
    const row = el(doc, "li", "fix-batch");
    row.dataset.state = view.state;
    const open = button(doc, "", () => { this.store.openBatch(batch.batch_id); }, "fix-batch-open");
    const bar = el(doc, "progress", "fix-progress");
    bar.max = Math.max(1, total);
    bar.value = view.processed;
    bar.setAttribute("aria-hidden", "true");
    open.append(el(doc, "strong", "", batch.title || "Исправления"),
      el(doc, "span", "diag-muted", [BATCH_STATES[view.state] ?? view.state, `${view.processed} из ${total}`,
        METHOD_WORDS[batch.method] ?? batch.method, batch.profile_id ?? "", clock(batch.created_at_ms)]
        .filter(Boolean).join(" · ")), bar);
    open.setAttribute("aria-label", `${batch.title}: ${BATCH_STATES[view.state] ?? view.state}, ` +
      `обработано ${view.processed} из ${total}`);
    row.append(open);
    return row;
  }
}
