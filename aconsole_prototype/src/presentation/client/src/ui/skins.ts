import type { ITheme } from "@xterm/xterm";
import type { UiMode, UiTheme } from "../store/ui_prefs";

/** One colour skin: its name in the settings and the console colours of both modes. */
export interface Skin {
  readonly id: UiTheme;
  readonly label: string;
  /** The two accents for the swatch in the settings. */
  readonly swatch: readonly [string, string];
  readonly dark: SkinConsole;
  readonly light: SkinConsole;
}

interface SkinConsole {
  /** Matches --console-bg of skins.css. */
  readonly background: string;
  readonly accent: string;
}

const GRAPHITE: Skin = { id: "graphite", label: "Графит", swatch: ["#ffa94d", "#ff5f87"],
  dark: { background: "#000000", accent: "#ffa94d" }, light: { background: "#fbfbfc", accent: "#d9720f" } };

export const SKINS: readonly Skin[] = [
  GRAPHITE,
  { id: "glass", label: "Синее стекло", swatch: ["#7cb9ff", "#3d6bb8"],
    dark: { background: "#0d131c", accent: "#7cb9ff" }, light: { background: "#fbfbfc", accent: "#2f6fd6" } },
  { id: "emerald", label: "Изумруд", swatch: ["#34d399", "#22c7e6"],
    dark: { background: "#030806", accent: "#34d399" }, light: { background: "#fbfbfc", accent: "#0e9f6e" } },
  { id: "amethyst", label: "Аметист", swatch: ["#b794ff", "#ff6ad5"],
    dark: { background: "#07050b", accent: "#b794ff" }, light: { background: "#fbfbfc", accent: "#7c4ddb" } },
  { id: "steel", label: "Сталь", swatch: ["#5ec8f2", "#b5e655"],
    dark: { background: "#0a0c0f", accent: "#5ec8f2" }, light: { background: "#fbfbfc", accent: "#0a84c1" } },
];

const DARK_ANSI: ITheme = {
  foreground: "#e6e8ec",
  black: "#1a1b1f", red: "#ff6b6b", green: "#4fd18b", yellow: "#f5c451",
  blue: "#6cb6ff", magenta: "#d38bff", cyan: "#4fd6d0", white: "#d4d6dc",
  brightBlack: "#6b6e78", brightRed: "#ff8a8a", brightGreen: "#7fe3ad", brightYellow: "#ffdc7a",
  brightBlue: "#9dceff", brightMagenta: "#e5b3ff", brightCyan: "#86e8e3", brightWhite: "#f5f6f8",
};

const LIGHT_ANSI: ITheme = {
  foreground: "#1d1f24",
  black: "#1d1f24", red: "#c8302f", green: "#16834f", yellow: "#9a6a00",
  blue: "#1f64c8", magenta: "#9a3fc0", cyan: "#0d7f8a", white: "#8a8f99",
  brightBlack: "#5c606b", brightRed: "#e0443f", brightGreen: "#1f9e60", brightYellow: "#b88200",
  brightBlue: "#2f7ae0", brightMagenta: "#b453d8", brightCyan: "#1597a3", brightWhite: "#3a3d45",
};

export function skinOf(id: UiTheme): Skin {
  return SKINS.find((skin) => skin.id === id) ?? GRAPHITE;
}

/** The xterm palette of a skin in a resolved mode. */
export function terminalTheme(id: UiTheme, mode: UiMode): ITheme {
  const console = skinOf(id)[mode];
  const alpha = mode === "dark" ? 0.3 : 0.22;
  return {
    ...(mode === "dark" ? DARK_ANSI : LIGHT_ANSI),
    background: console.background,
    cursor: console.accent,
    cursorAccent: console.background,
    selectionBackground: hexAlpha(console.accent, alpha),
  };
}

function hexAlpha(hex: string, alpha: number): string {
  const value = Number.parseInt(hex.slice(1), 16);
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
}
