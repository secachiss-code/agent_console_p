/** What AConsole, the companion and a site tab tell each other. */

import { limitRows, type LimitRow } from "./limits";

/** The protocol of the daemon, the page and the companion; an older part gets no work. */
export const PROTOCOL = 3;

/** A file that goes to the site before the text; its contents come part by part. */
export interface JobFile {
  readonly id: string;
  readonly name: string;
  readonly mime: string;
}

/** ``data`` is base64; ``error`` says why there is none. */
export interface FilePart {
  readonly data: string;
  readonly last: boolean;
  readonly error: string;
}

/** One question claimed by the page for one attempt. ``task`` is the conversation. */
export interface Job {
  readonly project: string;
  readonly task: string;
  readonly question: string;
  readonly attempt: string;
  readonly provider: string;
  /** Where the conversation goes on, or the start page of the site for a new one. */
  readonly url: string;
  readonly resumed: boolean;
  readonly mode: string;
  readonly prompt: string;
  readonly files: readonly JobFile[];
  /** The companion may ask AConsole for the one click on the send button. */
  readonly send: boolean;
  /** The AConsole tab that claimed it: rights and news go there first. */
  readonly page?: number;
}

/**
 * ``waiting`` for the field, ``inserted`` before the right to click, ``needs_user`` for a person,
 * ``submitting`` after the click until the site shows the question, then ``sent``.
 */
export type JobState = "waiting" | "blocked" | "inserted" | "needs_user" | "submitting" | "sent" |
  "uncertain" | "answering" | "ready" | "taken" | "saved" | "refused" | "closed" | "lost";

export type Delivery = "renew" | "needs_user" | "begin_send" | "sent" | "uncertain";

export interface DeliveryReply {
  readonly state: string;
  readonly granted: boolean;
  readonly windowMs: number;
  readonly reason: string;
}

export interface Answer {
  /** This delivery. */
  readonly id: string;
  /** The answer on the site: the same one again with the same text changes nothing. */
  readonly reply: string;
  readonly project: string;
  readonly task: string;
  readonly question: string;
  readonly attempt: string;
  readonly text: string;
  readonly sessionUrl: string;
  readonly takenAt: number;
}

/** A file that a person has downloaded from the site; ``path`` is where the browser has put it. */
export interface Download {
  readonly id: string;
  readonly project: string;
  readonly task: string;
  readonly question: string;
  readonly path: string;
  readonly takenAt: number;
}

export type FromPage =
  | { readonly kind: "reveal"; readonly project: string; readonly task: string; readonly question: string }
  | { readonly kind: "hello"; readonly version: string; readonly protocol: number }
  | { readonly kind: "send"; readonly job: Job }
  | { readonly kind: "done"; readonly id: string; readonly attempt: string; readonly error: string }
  | { readonly kind: "filed"; readonly id: string; readonly error: string }
  /** The CLI limits the page sees; an older companion drops this message. */
  | { readonly kind: "limits"; readonly rows: readonly LimitRow[] };

export type ToPage =
  | { readonly kind: "ready"; readonly version: string; readonly protocol: number; readonly instance: string }
  | { readonly kind: "state"; readonly project: string; readonly task: string; readonly question: string; readonly state: JobState; readonly note: string }
  | { readonly kind: "answer"; readonly answer: Answer }
  | { readonly kind: "download"; readonly download: Download }
  | {
    readonly kind: "deliver"; readonly project: string; readonly task: string; readonly question: string;
    readonly attempt: string; readonly event: Delivery; readonly reason: string;
  }
  | {
    readonly kind: "file"; readonly project: string; readonly task: string; readonly question: string;
    readonly attempt: string; readonly file: string; readonly offset: number;
  };

export type FromSite =
  | { readonly kind: "job" }
  /** Answered a second later: a hidden tab keeps time by it, as Chrome slows its own timers. */
  | { readonly kind: "pulse" }
  | { readonly kind: "state"; readonly attempt: string; readonly state: JobState; readonly base: string; readonly note: string }
  | { readonly kind: "deliver"; readonly attempt: string; readonly event: Delivery; readonly reason: string }
  | { readonly kind: "file"; readonly attempt: string; readonly file: string; readonly offset: number }
  /** The companion saves a file of AConsole itself: this download is no news. */
  | { readonly kind: "own"; readonly attempt: string; readonly url: string }
  | { readonly kind: "answer"; readonly attempt: string; readonly reply: string; readonly text: string; readonly sessionUrl: string };

/**
 * ``base``: the last answer seen before this question, so a reloaded tab does not take it again.
 * ``document``: the top document of the tab this job belongs to; ``granted``: a click was allowed.
 */
export interface TabJob {
  readonly job: Job;
  readonly state: JobState;
  readonly base: string;
  readonly document: string;
  readonly granted: boolean;
}

export type ToSite =
  | { readonly kind: "result"; readonly attempt: string; readonly error: string }
  | { readonly kind: "note"; readonly text: string }
  | { readonly kind: "next"; readonly found: TabJob };

/** Marks messages between the AConsole page and the companion in one window. */
export const PAGE = "aconsole-page";
export const COMPANION = "aconsole-companion";

const STATES: readonly string[] = ["waiting", "blocked", "inserted", "needs_user", "submitting", "sent",
  "uncertain", "answering", "ready", "taken", "saved", "refused", "closed", "lost"];
const EVENTS: readonly string[] = ["renew", "needs_user", "begin_send", "sent", "uncertain"];
const text = (value: unknown, limit = 300_000): value is string => typeof value === "string" && value.length <= limit;

/** A message of a site script, checked before the companion acts on it. */
export function siteMessage(raw: unknown): FromSite | null {
  if (typeof raw !== "object" || raw === null) return null;
  const item = raw as Record<string, unknown>;
  if (item["kind"] === "job" || item["kind"] === "pulse") return { kind: item["kind"] };
  if (!text(item["attempt"], 80)) return null;
  if (item["kind"] === "state" && STATES.includes(String(item["state"])) && text(item["base"]) && text(item["note"], 400)) {
    return raw as FromSite;
  }
  if (item["kind"] === "deliver" && EVENTS.includes(String(item["event"])) && text(item["reason"], 80)) return raw as FromSite;
  if (item["kind"] === "file" && text(item["file"], 80) && Number.isSafeInteger(item["offset"])) return raw as FromSite;
  if (item["kind"] === "own" && text(item["url"], 4000)) return raw as FromSite;
  if (item["kind"] === "answer" && text(item["reply"], 80) && text(item["text"], 8_000_000) && text(item["sessionUrl"], 4000)) {
    return raw as FromSite;
  }
  return null;
}

/** A message of the AConsole page, checked the same way. */
export function pageMessage(raw: unknown): FromPage | null {
  if (typeof raw !== "object" || raw === null) return null;
  const item = raw as Record<string, unknown>;
  if (item["kind"] === "hello" && text(item["version"], 80) && typeof item["protocol"] === "number") return raw as FromPage;
  if (item["kind"] === "reveal" && text(item["project"], 200) && text(item["task"], 200)
    && text(item["question"], 200)) return raw as FromPage;
  if (item["kind"] === "limits") {
    const rows = limitRows(item["rows"]);
    return rows === null ? null : { kind: "limits", rows };
  }
  if (item["kind"] === "filed" && text(item["id"], 80) && text(item["error"], 2000)) return raw as FromPage;
  if (item["kind"] === "done" && text(item["id"], 80) && text(item["attempt"], 80) && text(item["error"], 2000)) return raw as FromPage;
  if (item["kind"] !== "send" || typeof item["job"] !== "object" || item["job"] === null) return null;
  const job = item["job"] as Record<string, unknown>;
  const ids = ["project", "task", "question", "attempt", "provider", "mode"].every((key) => text(job[key], 200));
  return ids && text(job["url"], 4000) && text(job["prompt"]) && typeof job["send"] === "boolean"
    && typeof job["resumed"] === "boolean" ? raw as FromPage : null;
}
