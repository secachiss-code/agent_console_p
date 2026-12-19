/** Interface preferences of this browser: one source for every project of the window. */
export type UiLayout = "cards" | "panels";
export type UiDensity = "normal" | "compact";
export type UiGlass = "full" | "reduced";
export type UiMotion = "system" | "reduced";
/** The colour skin: «Графит» (black console, graphite column) or the blue glass of 0.2.29. */
export type UiTheme = "graphite" | "glass" | "emerald" | "amethyst" | "steel";
/** Light or dark; «system» follows prefers-color-scheme. */
export type UiModeChoice = "dark" | "light" | "system";
export type UiMode = "dark" | "light";

export const UI_THEMES: readonly UiTheme[] = ["graphite", "glass", "emerald", "amethyst", "steel"];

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

const listeners = new Set<(prefs: UiPrefs) => void>();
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

function load(): UiPrefs {
  const store = storage();
  let raw: unknown = null;
  try {
    raw = JSON.parse(store?.getItem(UI_PREFS_KEY) ?? "null");
  } catch {
    raw = null;
  }
  const prefs = parseUiPrefs(raw, raw === null ? store?.getItem(LEGACY_SKIN_KEY) ?? null : null);
  if (raw === null && store !== null) {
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
  current = next;
  try {
    storage()?.setItem(UI_PREFS_KEY, JSON.stringify(next));
  } catch { /* private mode: the window still follows */ }
  emit(next);
  return next;
}

/** Calls ``listener`` now and on every change, other windows of this browser included. */
export function watchUiPrefs(listener: (prefs: UiPrefs) => void): () => void {
  listeners.add(listener);
  if (!watching && typeof window !== "undefined") {
    watching = true;
    window.addEventListener("storage", (event) => {
      if (event.key !== UI_PREFS_KEY) return;
      current = null;
      emit(uiPrefs());
    });
    // «Тема: как в системе» follows the system while the page is open.
    systemLight()?.addEventListener("change", () => {
      if (uiPrefs().mode === "system") emit(uiPrefs());
    });
  }
  listener(uiPrefs());
  return () => { listeners.delete(listener); };
}

/** The document carries the choice as data attributes; the stylesheet does the rest. */
export function applyUiPrefs(root: HTMLElement, prefs: UiPrefs): void {
  root.dataset.layout = prefs.layout;
  root.dataset.density = prefs.density;
  root.dataset.glass = prefs.glass;
  root.dataset.motion = prefs.motion;
  root.dataset.theme = prefs.theme;
  root.dataset.mode = resolveMode(prefs.mode);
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

function emit(prefs: UiPrefs): void {
  for (const listener of listeners) listener(prefs);
}

/** For tests: forget the cached value. */
export function resetUiPrefsForTests(): void {
  current = null;
  listeners.clear();
}
