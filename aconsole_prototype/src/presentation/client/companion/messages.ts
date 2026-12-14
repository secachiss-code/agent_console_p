/** What AConsole, the companion and a site tab tell each other. */

/** One question of a conversation, handed over by a click in AConsole. ``task`` is the conversation. */
export interface Job {
  readonly project: string;
  readonly task: string;
  readonly provider: string;
  /** Where the conversation goes on, or the start page of the site for a new one. */
  readonly url: string;
  readonly resumed: boolean;
  readonly mode: string;
  readonly prompt: string;
  /** Take a finished answer without a click. */
  readonly auto: boolean;
  /** Press the send button of the site: the person asked for it in AConsole. */
  readonly send: boolean;
}

/** ``waiting`` for the input field, ``inserted`` for the person, then for the site. */
export type JobState = "waiting" | "blocked" | "inserted" | "answering" | "ready" | "taken" | "saved" | "refused" | "closed";

export interface Answer {
  /** This delivery. */
  readonly id: string;
  /** The answer on the site: a later delivery of the same one replaces its text. */
  readonly reply: string;
  readonly project: string;
  readonly task: string;
  readonly text: string;
  readonly sessionUrl: string;
  readonly takenAt: number;
}

export type FromPage =
  | { readonly kind: "hello"; readonly version: string }
  | { readonly kind: "send"; readonly job: Job }
  | { readonly kind: "done"; readonly id: string; readonly task: string; readonly error: string };

export type ToPage =
  | { readonly kind: "ready"; readonly version: string }
  | { readonly kind: "state"; readonly project: string; readonly task: string; readonly state: JobState }
  | { readonly kind: "answer"; readonly answer: Answer };

export type FromSite =
  | { readonly kind: "job" }
  | { readonly kind: "state"; readonly task: string; readonly state: JobState; readonly base: string }
  | { readonly kind: "answer"; readonly task: string; readonly reply: string; readonly text: string; readonly sessionUrl: string };

/** ``base``: the last answer seen before this question, so a reloaded tab does not take it again. */
export interface TabJob { readonly job: Job; readonly state: JobState; readonly base: string }
export type ToSite =
  | { readonly kind: "result"; readonly task: string; readonly error: string }
  | { readonly kind: "next"; readonly found: TabJob };

/** Marks messages between the AConsole page and the companion in one window. */
export const PAGE = "aconsole-page";
export const COMPANION = "aconsole-companion";
