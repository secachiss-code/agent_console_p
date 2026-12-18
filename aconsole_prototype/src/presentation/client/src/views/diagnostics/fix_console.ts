import type { FixEvent, FixEventsPage } from "../../contracts/fix_batch";
import { messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { button, el } from "./dom";

const PAGE = 400;
const LIMIT = 4000;

/**
 * The stream of one attempt: either the readable activity or the raw CLI
 * output. It reads by cursor, so a refresh asks only for the new lines; the
 * view sticks to the end until the person scrolls up.
 */
export class FixConsole {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly lines: HTMLElement;
  private readonly status: HTMLElement;
  private readonly jump: HTMLButtonElement;
  private attempt = "";
  private fixId = "";
  private next = 0;
  private busy = false;
  private stick = true;
  private count = 0;

  constructor(
    doc: Document, private readonly client: WsClient, private readonly kinds: readonly string[],
    label: string,
  ) {
    this.doc = doc;
    this.element = el(doc, "div", "fix-console");
    this.lines = el(doc, "ol", "fix-console-lines");
    this.lines.setAttribute("aria-label", label);
    this.lines.tabIndex = 0;
    this.lines.addEventListener("scroll", () => {
      const end = this.lines.scrollHeight - this.lines.scrollTop - this.lines.clientHeight < 24;
      this.stick = end;
      this.jump.hidden = end;
    });
    this.status = el(doc, "p", "diag-muted");
    this.status.setAttribute("role", "status");
    this.jump = button(doc, "К последним строкам", () => {
      this.stick = true;
      this.jump.hidden = true;
      this.lines.scrollTop = this.lines.scrollHeight;
    }, "diag-small fix-console-jump");
    this.jump.hidden = true;
    const copy = button(doc, "Копировать", () => {
      void doc.defaultView?.navigator.clipboard?.writeText(this.lines.innerText);
    }, "diag-small");
    const tools = el(doc, "div", "fix-console-tools");
    tools.append(this.status, this.jump, copy);
    this.element.append(tools, this.lines);
  }

  /** Follow another attempt, or the same one further. */
  async follow(fixId: string, attempt: string): Promise<void> {
    if (attempt !== this.attempt || fixId !== this.fixId) {
      this.attempt = attempt;
      this.fixId = fixId;
      this.next = 0;
      this.count = 0;
      this.stick = true;
      this.lines.replaceChildren();
    }
    if (!fixId || this.busy) return;
    this.busy = true;
    try {
      for (let round = 0; round < 10; round += 1) {
        const page = await this.client.request("fix.events", {
          fix_id: fixId, attempt_id: attempt, after: this.next, limit: PAGE,
        }) as FixEventsPage;
        if (fixId !== this.fixId) return;
        this.add(page.items);
        this.next = page.next_seq;
        this.status.textContent = page.truncated ? "Журнал обрезан по размеру: показаны последние строки."
          : page.running ? "Идёт…" : this.count ? "" : "Строк пока нет.";
        if (!page.more) break;
      }
    } catch (error) {
      this.status.textContent = messageOf(error);
    } finally {
      this.busy = false;
    }
  }

  private add(events: readonly FixEvent[]): void {
    const doc = this.doc;
    const fresh = events.filter((event) => this.kinds.includes(event.kind));
    for (const event of fresh) {
      const row = el(doc, "li", "fix-line", event.text || " ");
      row.dataset.kind = event.kind;
      row.title = new Date(event.at_ms).toLocaleTimeString("ru");
      this.lines.append(row);
      this.count += 1;
    }
    while (this.lines.childElementCount > LIMIT) this.lines.firstElementChild?.remove();
    if (this.stick && fresh.length) this.lines.scrollTop = this.lines.scrollHeight;
  }
}
