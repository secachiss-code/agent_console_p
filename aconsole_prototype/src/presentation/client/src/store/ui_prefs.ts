import { applySkin, skinOf, UI_THEMES, type UiMode, type UiTheme } from "../ui/skins";

export { UI_THEMES, type UiMode, type UiTheme } from "../ui/skins";

/** Interface preferences of this browser: one source for every project of the window. */
export type UiLayout = "cards" | "panels";
export type UiDensity = "normal" | "compact";
export type UiGlass = "full" | "reduced";
export type UiMotion = "system" | "reduced";
/** Light or dark; «system» follows prefers-color-scheme. */
export type UiModeChoice = "dark" | "light" | "system";

export interface UiPrefs {
  readonly cliInterface: "unified" | "native";
  readonly layout: UiLayout;
  readonly density: UiDensity;
  readonly glass: UiGlass;
  readonly motion: UiMotion;
  readonly theme: UiTheme;
  readonly mode: UiModeChoice;
}

export const DEFAULT_UI_PREFS: UiPrefs = {
  cliInterface: "unified", layout: "cards", density: "normal", glass: "full", motion: "system", theme: "graphite", mode: "dark",
};

export const UI_PREFS_KEY = "aconsole.ui";
/** The skin of 0.2.8–0.2.28; read once into ``layout``. */
const LEGACY_SKIN_KEY = "aconsole.skin";

export type UiPrefsChange = "initial" | "local" | "external" | "system" | "storage-error";
const listeners = new Set<(prefs: UiPrefs, reason: UiPrefsChange) => void>();
let current: UiPrefs | null = null;
let watching = false;

function storage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

function pick<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T {
  return allowed.includes(value as T) ? value as T : fallback;
}

export function parseUiPrefs(raw: unknown, legacySkin: string | null = null): UiPrefs {
  const record = typeof raw === "object" && raw !== null ? raw as Record<string, unknown> : {};
  const legacy = legacySkin === "panels" || legacySkin === "cards" ? legacySkin : undefined;
  return {
    cliInterface: pick(record["cliInterface"], ["unified", "native"], DEFAULT_UI_PREFS.cliInterface),
    layout: pick(record["layout"] ?? legacy, ["cards", "panels"], DEFAULT_UI_PREFS.layout),
    density: pick(record["density"], ["normal", "compact"], DEFAULT_UI_PREFS.density),
    glass: pick(record["glass"], ["full", "reduced"], DEFAULT_UI_PREFS.glass),
    motion: pick(record["motion"], ["system", "reduced"], DEFAULT_UI_PREFS.motion),
    theme: pick(record["theme"], UI_THEMES, DEFAULT_UI_PREFS.theme),
    mode: pick(record["mode"], ["dark", "light", "system"], DEFAULT_UI_PREFS.mode),
  };
}

function load(migrate = true): UiPrefs {
  const store = storage();
  let raw: unknown = null;
  try {
    raw = JSON.parse(store?.getItem(UI_PREFS_KEY) ?? "null");
  } catch {
    raw = null;
  }
  let legacy: string | null = null;
  if (raw === null) {
    try { legacy = store?.getItem(LEGACY_SKIN_KEY) ?? null; } catch { /* unavailable storage */ }
  }
  const prefs = parseUiPrefs(raw, legacy);
  if (migrate && raw === null && store !== null) {
    try {
      store.setItem(UI_PREFS_KEY, JSON.stringify(prefs));
    } catch { /* private mode */ }
  }
  return prefs;
}

export function uiPrefs(): UiPrefs {
  current ??= load();
  return current;
}

export function setUiPrefs(change: Partial<UiPrefs>): UiPrefs {
  const next = parseUiPrefs({ ...uiPrefs(), ...change });
  if (Object.keys(next).every((key) => next[key as keyof UiPrefs] === uiPrefs()[key as keyof UiPrefs])) return uiPrefs();
  current = next;
  let saved = false;
  try {
    const store = storage();
    if (store !== null) { store.setItem(UI_PREFS_KEY, JSON.stringify(next)); saved = true; }
  } catch { /* private mode: the window still follows */ }
  emit(next, saved ? "local" : "storage-error");
  return next;
}

/** Calls ``listener`` now and on every change, other windows of this browser included. */
export function watchUiPrefs(listener: (prefs: UiPrefs, reason: UiPrefsChange) => void): () => void {
  listeners.add(listener);
  if (!watching && typeof window !== "undefined") {
    watching = true;
    window.addEventListener("storage", (event) => {
      if (event.key !== null && event.key !== UI_PREFS_KEY) return;
      if (event.storageArea && event.storageArea !== storage()) return;
      current = load(false);
      emit(current, "external");
    });
    // «Тема: как в системе» follows the system while the page is open.
    for (const query of MATERIAL_QUERIES) {
      window.matchMedia?.(query).addEventListener("change", () => { emit(uiPrefs(), "system"); });
    }
    systemLight()?.addEventListener("change", () => {
      if (uiPrefs().mode === "system") emit(uiPrefs(), "system");
    });
  }
  listener(uiPrefs(), "initial");
  return () => { listeners.delete(listener); };
}

/** The document carries the choice as data attributes; the stylesheet does the rest. */
export function applyUiPrefs(root: HTMLElement, prefs: UiPrefs): void {
  root.dataset.layout = prefs.layout;
  root.dataset.density = prefs.density;
  root.dataset.glass = prefs.glass;
  const view = root.ownerDocument?.defaultView;
  root.dataset.material = prefs.glass === "full" && transparencyReason(view) ? "reduced" : prefs.glass;
  root.dataset.motion = prefs.motion;
  if (root.dataset.theme !== prefs.theme) applySkin(root, skinOf(prefs.theme));
  root.dataset.mode = resolveMode(prefs.mode);
}

const MATERIAL_QUERIES = ["(prefers-reduced-transparency: reduce)", "(forced-colors: active)"];

export function transparencyReason(view: (Window & typeof globalThis) | null | undefined): string {
  if (MATERIAL_QUERIES.some((query) => view?.matchMedia?.(query).matches)) {
    return "Выбрано стекло. Сейчас панели непрозрачны из-за настроек системы";
  }
  if (view?.CSS && !view.CSS.supports("backdrop-filter", "blur(1px)") &&
    !view.CSS.supports("-webkit-backdrop-filter", "blur(1px)")) return "Браузер не поддерживает размытие";
  return "";
}

function systemLight(): MediaQueryList | null {
  return typeof window === "undefined" || typeof window.matchMedia !== "function"
    ? null : window.matchMedia("(prefers-color-scheme: light)");
}

/** The mode the page shows now: «system» becomes light or dark. */
export function resolveMode(choice: UiModeChoice): UiMode {
  if (choice !== "system") return choice;
  return systemLight()?.matches === true ? "light" : "dark";
}

function emit(prefs: UiPrefs, reason: UiPrefsChange): void {
  for (const listener of listeners) listener(prefs, reason);
}

/** For tests: forget the cached value. */
export function resetUiPrefsForTests(): void {
  current = null;
  listeners.clear();
}
