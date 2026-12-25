import {
  COMPANION, PAGE, PROTOCOL, type Answer, type DeliveryReply, type Download, type FilePart, type FromPage, type Job, type JobState, type ToPage,
} from "../../companion/messages";
import type { LimitRow } from "../../companion/limits";
import type { WebClaim, WebDelivery } from "../contracts/web_queue";
import type { WebFilePart } from "../contracts/web_work";
import type { WsClient } from "../transport/ws_client";
import { detailsOf, messageOf } from "./project_state_follower";

/** One command is one WebSocket message of at most 256 KiB, its envelope included. */
export const MAX_COMMAND_BYTES = 250_000;
const REPLY_MS = 5000;
/** Leases end by themselves; a quiet page asks again now and then. */
const CLAIM_EVERY_MS = 15_000;

/** The whole command as it goes over the socket, measured in bytes. */
export function tooLarge(params: unknown, method = "web.import"): boolean {
  const envelope = { jsonrpc: "2.0", id: 2 ** 31, method, params };
  return new TextEncoder().encode(JSON.stringify(envelope)).length > MAX_COMMAND_BYTES;
}

/** The texts of the daemon's refusals that a person may meet in the card or the panel. */
const REASONS: Readonly<Record<string, string>> = {
  reply_conflict: "этот ответ сайта уже сохранён с другим текстом",
  answer_conflict: "у вопроса уже есть ответ",
  stale_attempt: "эта попытка уже не действует",
  dialog_closed: "беседа закрыта",
};

/**
 * The browser companion as one project sees it.
 *
 * It lives as long as the project is open in the page, not as long as its "Web" panel:
 * it claims questions of the project one at a time and saves answers whenever they come.
 */
export class CompanionLink {
  /** The build of the installed companion; ``null`` while none has answered. */
  version: string | null = null;
  /** The companion speaks another protocol: it gets no work until it is reloaded. */
  outdated = false;
  /** Grows with every saved answer and every change made elsewhere. */
  received = 0;
  /** What the companion sees, by conversation. */
  readonly states = new Map<string, JobState>();
  private readonly questions = new Map<string, string>();
  readonly errors = new Map<string, string>();
  private instance = "";
  private ready = false;
  private claiming = false;
  private again = false;
  private readonly saving = new Set<string>();
  private readonly timer: ReturnType<typeof setInterval>;
  private stopNotices: () => void = () => {};
  private readonly listeners = new Set<() => void>();
  private readonly heard = (event: MessageEvent<unknown>): void => {
    if (event.source !== window || event.origin !== window.location.origin) return;
    const data = event.data as { readonly from?: unknown; readonly message?: ToPage; readonly call?: string } | null;
    if (data?.from === COMPANION && data.message !== undefined) this.hear(data.message, data.call);
  };

  constructor(private readonly client: WsClient, private readonly project: string) {
    window.addEventListener("message", this.heard);
    this.stopNotices = client.onNotice((method) => {
      if (method !== "web.changed") return;
      this.received += 1;
      this.changed();
      void this.deliver();
    });
    this.timer = setInterval(() => { void this.deliver(); }, CLAIM_EVERY_MS);
  }

  /** Claim the questions that wait, one at a time, and hand each to the companion. */
  async deliver(): Promise<void> {
    if (!this.ready || this.version === null || this.outdated || this.instance === "") return;
    if (this.claiming) {
      this.again = true;
      return;
    }
    this.claiming = true;
    try {
      for (;;) {
        const found = await this.client.request("web.claim", { protocol: PROTOCOL, instance: this.instance }) as WebClaim;
        if (found.reason === "protocol_outdated") {
          this.outdated = true;
          this.changed();
          break;
        }
        const job = found.job;
        if (job === null || job === undefined) break;
        try {
          await this.send({ project: this.project, task: job.task_id, question: job.question_id, attempt: job.attempt_id,
            provider: job.provider_id, url: job.url, resumed: job.resumed, mode: job.mode, prompt: job.prompt,
            send: job.send,
            files: (job.files ?? []).map((file) => ({ id: file.file_id, name: file.name, mime: file.mime })) });
        } catch (reason) {
          this.errors.set(job.task_id, messageOf(reason));
          this.changed();
          // The lease ends by itself and the question waits for the next claim.
          break;
        }
      }
    } catch {
      // The next notice, hello or tick tries again.
    } finally {
      this.claiming = false;
    }
    if (this.again) {
      this.again = false;
      await this.deliver();
    }
  }

  /** The project can save answers now: ask for those that wait. */
  hello(expected = ""): void {
    this.ready = true;
    this.post({ kind: "hello", version: expected, protocol: PROTOCOL });
  }

  /** Ignore a previous question's tab while the next one is still queued. */
  canReveal(task: string, question: string): boolean {
    const state = this.states.get(task);
    return this.questions.get(task) === question && state !== undefined &&
      ["waiting", "blocked", "needs_user", "ready", "uncertain", "submitting"].includes(state);
  }

  /** Show the tab already working on this question, only from an explicit user action. */
  reveal(task: string, question: string): void {
    this.post({ kind: "reveal", project: this.project, task, question });
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  dispose(): void {
    this.stopNotices();
    clearInterval(this.timer);
    window.removeEventListener("message", this.heard);
    this.listeners.clear();
  }

  /** Give a claimed job to the companion; resolves when it has taken it. */
  private async send(job: Job): Promise<void> {
    this.questions.delete(job.task);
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
        finish(() => { fail(new Error("Расширение не ответило. Обновите эту страницу.")); });
      }, REPLY_MS);
      this.post({ kind: "send", job });
    });
  }

  private hear(message: ToPage, call: string | undefined): void {
    if (message.kind === "ready") {
      // A companion that has just arrived does not know this page yet.
      if (message.version === "") {
        if (this.ready) this.hello();
        return;
      }
      this.version = message.version;
      this.instance = message.instance;
      this.outdated = message.protocol !== PROTOCOL;
      void this.deliver();
    } else if (message.kind === "state") {
      if (message.project !== this.project) return;
      this.questions.set(message.task, message.question);
      this.states.set(message.task, message.state);
      if (message.note) this.errors.set(message.task, message.note);
    } else if (message.kind === "deliver") {
      if (message.project !== this.project || call === undefined) return;
      void this.relay(message, call);
      return;
    } else if (message.kind === "file") {
      if (message.project === this.project && call !== undefined) void this.fetch(message, call);
      return;
    } else if (message.kind === "download") {
      if (message.download.project === this.project && this.ready) void this.receive(message.download);
      return;
    } else {
      if (message.answer.project === this.project && this.ready) void this.save(message.answer);
      return;
    }
    this.changed();
  }

  /** An event of an attempt goes to the daemon; its reply goes back to the tab of the site. */
  private async relay(message: Extract<ToPage, { kind: "deliver" }>, call: string): Promise<void> {
    let reply: DeliveryReply | null = null;
    try {
      const result = await this.client.request("web.delivery", {
        task_id: message.task, question_id: message.question, attempt_id: message.attempt,
        event: message.event, reason: message.reason }) as WebDelivery;
      reply = { state: result.state, granted: result.granted ?? false, windowMs: result.window_ms ?? 0,
        reason: result.reason ?? "" };
    } catch (reason) {
      reply = { state: "", granted: false, windowMs: 0, reason: messageOf(reason) };
    }
    window.postMessage({ from: PAGE, call, reply }, window.location.origin);
  }

  /** One part of a file for the tab that holds its question. */
  private async fetch(message: Extract<ToPage, { kind: "file" }>, call: string): Promise<void> {
    let reply: FilePart;
    try {
      const part = await this.client.request("web.file", { task_id: message.task, question_id: message.question,
        attempt_id: message.attempt, file_id: message.file, offset: message.offset }) as WebFilePart;
      reply = { data: part.data, last: part.last, error: "" };
    } catch (reason) {
      reply = { data: "", last: true, error: messageOf(reason) };
    }
    window.postMessage({ from: PAGE, call, reply }, window.location.origin);
  }

  private async save(answer: Answer): Promise<void> {
    if (this.saving.has(answer.id)) return;
    this.saving.add(answer.id);
    let error = "";
    try {
      const params = { task_id: answer.task, question_id: answer.question, attempt_id: answer.attempt,
        reply_id: answer.reply, text: answer.text, session_url: answer.sessionUrl, sources: [] };
      if (tooLarge(params)) throw new Error("Ответ больше 240 КБ. Выделите часть и заберите её.");
      await this.client.request("web.import", params);
      this.received += 1;
      this.errors.delete(answer.task);
    } catch (reason) {
      const code = String(detailsOf(reason)["reason"] ?? "");
      error = REASONS[code] ?? messageOf(reason);
      this.errors.set(answer.task, error);
    } finally {
      this.saving.delete(answer.id);
    }
    this.post({ kind: "done", id: answer.id, attempt: answer.attempt, error });
    this.changed();
  }

  /** A file downloaded from the site; the daemon reads it from the disk. */
  private async receive(download: Download): Promise<void> {
    if (this.saving.has(download.id)) return;
    this.saving.add(download.id);
    let error = "";
    try {
      await this.client.request("web.receive", { file_id: download.id, task_id: download.task,
        question_id: download.question, path: download.path });
    } catch (reason) {
      error = messageOf(reason);
    } finally {
      this.saving.delete(download.id);
    }
    this.post({ kind: "filed", id: download.id, error });
  }

  private post(message: FromPage): void {
    window.postMessage({ from: PAGE, message }, window.location.origin);
  }

  private changed(): void {
    for (const listener of [...this.listeners]) listener();
  }
}

let lastLimits = "";
let lastLimitsAt = 0;

/** Hand the CLI limits of this page to the companion: on a change, and once a minute so it knows they are live. */
export function shareLimits(rows: readonly LimitRow[]): void {
  const key = JSON.stringify(rows);
  if (key === lastLimits && Date.now() - lastLimitsAt < 60_000) return;
  lastLimits = key;
  lastLimitsAt = Date.now();
  const message: FromPage = { kind: "limits", rows };
  window.postMessage({ from: PAGE, message }, window.location.origin);
}
