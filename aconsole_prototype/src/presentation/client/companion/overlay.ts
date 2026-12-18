import { FOLDED_KEY, LIMITS_KEY, SHOWN_KEY, keptRows, renderLimits, severity, tightest } from "./limits";

/**
 * The limits window on the sites of the models: a separate glass card at the bottom left,
 * away from the AConsole card at the top right. It is there only while the popup's switch is on.
 */
const host = document.createElement("div");
const root = host.attachShadow({ mode: "open" });
host.style.cssText = "position:fixed;left:16px;bottom:16px;z-index:2147483646";
const box = document.createElement("section");
box.setAttribute("role", "dialog");
box.setAttribute("aria-label", "Лимиты CLI");
box.style.cssText = "width:260px;max-height:60vh;overflow:auto;padding:12px 14px;" +
  "border:1px solid rgb(255 255 255 / 12%);border-radius:16px;background:rgb(21 29 41 / 86%);" +
  "backdrop-filter:blur(24px) saturate(150%);-webkit-backdrop-filter:blur(24px) saturate(150%);" +
  "color:#f1f5f9;font:13px/1.45 Inter,system-ui,sans-serif;" +
  "box-shadow:inset 0 1px 0 rgb(255 255 255 / 8%),0 16px 40px rgb(0 0 0 / 45%)";
const head = document.createElement("div");
head.style.cssText = "display:flex;align-items:center;gap:8px";
const title = document.createElement("button");
title.type = "button";
title.style.cssText = "flex:1;display:flex;align-items:center;gap:8px;padding:0;border:0;background:none;" +
  "color:inherit;font:inherit;font-weight:700;cursor:pointer;text-align:left";
const dot = document.createElement("span");
dot.style.cssText = "width:10px;height:10px;border-radius:50%";
const label = document.createElement("span");
title.append(dot, label);
const close = document.createElement("button");
close.type = "button";
close.textContent = "×";
close.title = "Скрыть лимиты (включить снова — в меню расширения)";
close.setAttribute("aria-label", "Скрыть лимиты");
close.style.cssText = "width:24px;height:24px;border:0;border-radius:8px;background:rgb(255 255 255 / 6%);" +
  "color:#cbd5e1;font:16px/1 system-ui;cursor:pointer";
head.append(title, close);
const body = document.createElement("div");
body.style.cssText = "margin-top:10px";
box.append(head, body);
root.append(box);

let folded = false;
title.addEventListener("click", () => { void chrome.storage.local.set({ [FOLDED_KEY]: !folded }); });
close.addEventListener("click", () => { void chrome.storage.local.set({ [SHOWN_KEY]: false }); });

async function draw(): Promise<void> {
  if (chrome.runtime.id === undefined) {
    host.remove();
    return;
  }
  const stored = await chrome.storage.local.get(null);
  if (stored[SHOWN_KEY] === false) {
    host.remove();
    return;
  }
  folded = stored[FOLDED_KEY] === true;
  const rows = keptRows(stored[LIMITS_KEY]);
  const now = Date.now();
  const top = tightest(rows, now);
  const colors = { normal: "#4fce8f", warning: "#f0b429", critical: "#ff6b6b" } as const;
  dot.style.background = top === null ? "#7d8ba0" : colors[severity(top)];
  label.textContent = top === null || !folded ? "Лимиты CLI" : `Лимиты CLI · ${Math.round(100 - top)}%`;
  title.setAttribute("aria-expanded", String(!folded));
  body.hidden = folded;
  if (!folded) body.replaceChildren(renderLimits(document, rows, now));
  if (!host.isConnected) document.documentElement.append(host);
}

chrome.storage.onChanged.addListener((_changes, area) => { if (area === "local") void draw(); });
// The ages and the reset times move with the clock.
const timer = setInterval(() => {
  if (chrome.runtime.id === undefined) clearInterval(timer);
  void draw();
}, 30_000);
void draw();
