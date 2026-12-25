/** Set by the build; only the browser tests make it shorter. */
declare const ACONSOLE_SEND_PAUSE_MS: number;

/** The longest wait between the text in the field and the click, the same as a person's look at it. */
export const SEND_PAUSE_MS = typeof ACONSOLE_SEND_PAUSE_MS === "number" ? ACONSOLE_SEND_PAUSE_MS : 20_000;

/** A new random wait for each question, from nothing to ``limit``. */
export function sendPause(limit = SEND_PAUSE_MS, random: () => number = Math.random): number {
  return Math.round(random() * limit);
}
