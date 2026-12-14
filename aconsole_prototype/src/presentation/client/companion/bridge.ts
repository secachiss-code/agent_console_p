import { COMPANION, PAGE, type FromPage, type ToPage } from "./messages";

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

const post = (message: ToPage): void => {
  window.postMessage({ from: COMPANION, message }, window.location.origin);
};
const fromCompanion = (message: unknown): void => { post(message as ToPage); };

const heard = (event: MessageEvent<unknown>): void => {
  if (event.source !== window || event.origin !== window.location.origin) return;
  if (chrome.runtime.id === undefined) {
    window.removeEventListener("message", heard);
    return;
  }
  const data = event.data as { readonly from?: unknown; readonly message?: FromPage } | null;
  if (data?.from === PAGE && data.message !== undefined) {
    void chrome.runtime.sendMessage(data.message).catch(() => undefined);
  }
};

window.addEventListener("message", heard);
chrome.runtime.onMessage.addListener(fromCompanion);
shared.aconsoleBridge = () => {
  window.removeEventListener("message", heard);
  chrome.runtime.onMessage.removeListener(fromCompanion);
};
// The page may have said hello before this script was there: ask it to repeat.
post({ kind: "ready", version: "" });
