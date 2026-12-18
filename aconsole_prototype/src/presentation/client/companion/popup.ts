import { LIMITS_KEY, SHOWN_KEY, keptRows, renderLimits } from "./limits";

/** The popup of the companion: every agent's limits and the switch for showing them. */
const shown = document.getElementById("shown") as HTMLInputElement;
const list = document.getElementById("limits") as HTMLElement;

async function draw(): Promise<void> {
  const stored = await chrome.storage.local.get(null);
  shown.checked = stored[SHOWN_KEY] !== false;
  list.replaceChildren(renderLimits(document, keptRows(stored[LIMITS_KEY]), Date.now()));
}

shown.addEventListener("change", () => { void chrome.storage.local.set({ [SHOWN_KEY]: shown.checked }); });
chrome.storage.onChanged.addListener((_changes, area) => { if (area === "local") void draw(); });
void draw();
