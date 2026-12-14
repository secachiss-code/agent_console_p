import {
  COMPANION, PAGE, type Answer, type FromPage, type Job, type JobState, type ToPage,
} from "../../companion/messages";
import type { WsClient } from "../transport/ws_client";
import { messageOf } from "./project_state_follower";

/** One command is one WebSocket message of at most 256 KiB, its envelope included. */
export const MAX_COMMAND_BYTES = 250_000;
const REPLY_MS = 5000;

export function tooLarge(params: unknown): boolean {
  return new TextEncoder().encode(JSON.stringify(params)).length > MAX_COMMAND_BYTES;
}

/**
 * The browser companion as one project sees it.
 *
 * It lives as long as the project is open in the page, not as long as its "Web" panel:
 * an answer is saved whenever the site has finished it.
 */
export class CompanionLink {
  /** The build of the installed companion; ``null`` while none has answered. */
  version: string | null = null;
  /** Grows with every saved answer. */
  received = 0;
  readonly states = new Map<string, JobState>();
  readonly errors = new Map<string, string>();
  private expected = "";
  private ready = false;
  private readonly saving = new Set<string>();
  private readonly listeners = new Set<() => void>();
  private readonly heard = (event: MessageEvent<unknown>): void => {
    if (event.source !== window || event.origin !== window.location.origin) return;
    const data = event.data as { readonly from?: unknown; readonly message?: ToPage } | null;
    if (data?.from === COMPANION && data.message !== undefined) this.hear(data.message);
  };

  constructor(private readonly client: WsClient, private readonly project: string) {
    window.addEventListener("message", this.heard);
  }

  /** The project can save answers now: ask for those that wait. */
  hello(expected = this.expected): void {
    this.expected = expected;
    this.ready = true;
    this.post({ kind: "hello", version: expected });
  }

  /** Open the site of ``job`` in a new tab; resolves when the companion has taken it. */
  async send(job: Omit<Job, "project">): Promise<void> {
    this.states.delete(job.task);
    this.errors.delete(job.task);
    await new Promise<void>((done, fail) => {
      const finish = (act: () => void): void => {
        clearTimeout(timer);
        stop();
        act();
      };
      const stop = this.subscribe(() => { if (this.states.has(job.task)) finish(done); });
      const timer = setTimeout(() => {
        finish(() => { fail(new Error("Расширение не ответило. Обновите эту страницу и попробуйте ещё раз.")); });
      }, REPLY_MS);
      this.post({ kind: "send", job: { ...job, project: this.project } });
    });
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  dispose(): void {
    window.removeEventListener("message", this.heard);
    this.listeners.clear();
  }

  private hear(message: ToPage): void {
    if (message.kind === "ready") {
      // A companion that has just arrived does not know this page yet.
      if (message.version === "") {
        if (this.ready) this.hello();
        return;
      }
      this.version = message.version;
    } else if (message.kind === "state") {
      if (message.project !== this.project) return;
      this.states.set(message.task, message.state);
    } else {
      if (message.answer.project === this.project && this.ready) void this.save(message.answer);
      return;
    }
    this.changed();
  }

  private async save(answer: Answer): Promise<void> {
    if (this.saving.has(answer.id)) return;
    this.saving.add(answer.id);
    let error = "";
    try {
      const params = { task_id: answer.task, reply_id: answer.reply, text: answer.text, session_url: answer.sessionUrl, sources: [] };
      if (tooLarge(params)) throw new Error("Ответ больше 240 КБ. Выделите часть и заберите её.");
      await this.client.request("web.import", params);
      this.received += 1;
      this.errors.delete(answer.task);
    } catch (reason) {
      error = messageOf(reason);
      this.errors.set(answer.task, error);
    } finally {
      this.saving.delete(answer.id);
    }
    this.post({ kind: "done", id: answer.id, task: answer.task, error });
    this.changed();
  }

  private post(message: FromPage): void {
    window.postMessage({ from: PAGE, message }, window.location.origin);
  }

  private changed(): void {
    for (const listener of [...this.listeners]) listener();
  }
}
