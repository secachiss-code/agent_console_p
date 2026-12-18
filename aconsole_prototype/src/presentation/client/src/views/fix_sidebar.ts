import type { FixBatches, FixBatchView } from "../contracts/fix_batch";
import type { WsClient } from "../transport/ws_client";
import { afterPress, gateKey } from "../ui/press_gate";

const NOTICE = "fix.changed";
const THROTTLE_MS = 600;
const KEEP_ENDED_MS = 15 * 60_000;
const WORDS: Readonly<Record<string, string>> = {
  running: "выполняется", paused: "пауза", review: "ждёт решения", done: "готово", stopped: "остановлено",
};

/**
 * The batches of fixes in the project sidebar, under the sessions: one row per
 * batch that still runs, waits for a decision, or ended a moment ago. A row
 * opens the batch in Index → Diagnostics → Исправления.
 */
export class FixSidebar {
  readonly element: HTMLUListElement;
  private readonly doc: Document;
  private readonly stops: (() => void)[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private request = 0;
  private shown = "";
  private readonly gate = gateKey("fix-sidebar");

  constructor(doc: Document, private readonly client: WsClient, private readonly open: (batchId: string) => void,
    private readonly busy: (profiles: readonly string[]) => void = () => {}) {
    this.doc = doc;
    this.element = doc.createElement("ul");
    this.element.className = "client-fix-sessions";
    this.element.setAttribute("aria-label", "Исправления");
    this.element.hidden = true;
    this.stops.push(client.onNotice((method) => { if (method === NOTICE) this.later(); }));
    this.stops.push(client.onState((state) => { if (state === "open") this.later(); }));
    if (client.state === "open") this.later();
  }

  dispose(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    for (const stop of this.stops) stop();
    this.element.remove();
  }

  private later(): void {
    if (this.timer !== null) return;
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.load();
    }, THROTTLE_MS);
  }

  private async load(): Promise<void> {
    const request = ++this.request;
    let answer: FixBatches;
    try {
      answer = await this.client.request("fix.batch", { batch_id: "" }) as FixBatches;
    } catch {
      return;  // No project here, or no link: the sidebar simply shows nothing new.
    }
    if (request !== this.request) return;
    this.busy(answer.busy_profiles ?? []);
    if ((answer.busy_profiles ?? []).length > 0) this.later();  // Thaw promptly when it ends.
    const now = Date.now();
    const visible = answer.items.filter((view) => !["done", "stopped"].includes(view.state)
      || now - (view.batch.finished_at_ms ?? view.batch.created_at_ms) < KEEP_ENDED_MS);
    this.draw(visible);
  }

  private draw(batches: readonly FixBatchView[]): void {
    const key = batches.map((view) => `${view.batch.batch_id}:${view.state}:${view.processed}`).join("|");
    if (key === this.shown) return;
    afterPress(this.doc, this.gate, () => {
      this.shown = key;
      this.element.hidden = batches.length === 0;
      this.element.replaceChildren(...batches.map((view) => this.row(view)));
    });
  }

  private row(view: FixBatchView): HTMLElement {
    const doc = this.doc;
    const batch = view.batch;
    const item = doc.createElement("li");
    item.className = "client-fix-session";
    item.dataset.state = view.state;
    const line = doc.createElement("div");
    line.className = "client-session-row";
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "client-fix-button";
    button.dataset.role = "fix-session";
    const title = batch.title || "Исправления";
    button.textContent = title;
    const total = batch.total ?? 0;
    const state = WORDS[view.state] ?? view.state;
    button.title = `${title} · ${state} · обработано ${view.processed} из ${total}`;
    button.setAttribute("aria-label", `${title}: ${state}, обработано ${view.processed} из ${total}`);
    button.addEventListener("click", () => { this.open(batch.batch_id); });
    const mark = doc.createElement("span");
    mark.className = "session-mark client-fix-mark";
    mark.setAttribute("aria-hidden", "true");
    mark.dataset.state = view.state;
    mark.textContent = view.state === "running" ? `${view.processed}/${total}`
      : view.state === "review" ? "?" : view.state === "paused" ? "Ⅱ" : "✓";
    line.append(button, mark);
    item.append(line);
    return item;
  }
}
