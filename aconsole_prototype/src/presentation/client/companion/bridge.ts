import { COMPANION, PAGE, type DeliveryReply, type FromPage, type ToPage } from "./messages";

/**
 * Runs in the AConsole page and passes messages between it and the companion.
 *
 * Chrome may start it twice in one page: by the manifest and after an installation. Only the
 * newest copy works, or every question would be sent twice.
 */
const shared = globalThis as { aconsoleBridge?: () => void };
try {
  shared.aconsoleBridge?.();
} catch {
  // That copy belongs to a companion that has been updated; it is silent already.
}

const REPLY_MS = 20_000;
const waiting = new Map<string, (reply: DeliveryReply | null) => void>();

const post = (message: ToPage, call?: string): void => {
  window.postMessage({ from: COMPANION, message, call }, window.location.origin);
};

/** Events of attempts wait for the daemon's answer: the companion clicks only on a grant. */
const fromCompanion = (message: unknown, _sender: unknown, reply: (value: unknown) => void): boolean | void => {
  const item = message as ToPage;
  if (item.kind !== "deliver") {
    post(item);
    return;
  }
  const call = crypto.randomUUID();
  const timer = setTimeout(() => { waiting.delete(call); reply(null); }, REPLY_MS);
  waiting.set(call, (value) => { clearTimeout(timer); waiting.delete(call); reply(value); });
  post(item, call);
  return true;
};

const heard = (event: MessageEvent<unknown>): void => {
  if (event.source !== window || event.origin !== window.location.origin) return;
  if (chrome.runtime.id === undefined) {
    window.removeEventListener("message", heard);
    return;
  }
  const data = event.data as {
    readonly from?: unknown; readonly message?: FromPage; readonly call?: string; readonly reply?: DeliveryReply;
  } | null;
  if (data?.from !== PAGE) return;
  if (data.call !== undefined) waiting.get(data.call)?.(data.reply ?? null);
  else if (data.message !== undefined) void chrome.runtime.sendMessage(data.message).catch(() => undefined);
};

window.addEventListener("message", heard);
chrome.runtime.onMessage.addListener(fromCompanion);
shared.aconsoleBridge = () => {
  window.removeEventListener("message", heard);
  chrome.runtime.onMessage.removeListener(fromCompanion);
};
// The page may have said hello before this script was there: ask it to repeat.
post({ kind: "ready", version: "", protocol: 0, instance: "" });
