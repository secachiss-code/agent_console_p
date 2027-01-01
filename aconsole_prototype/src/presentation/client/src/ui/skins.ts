import type { ITheme } from "@xterm/xterm";

export type UiMode = "dark" | "light";

interface Palette {
  readonly base: string;
  readonly surface: string;
  readonly raised: string;
  readonly sidebar: string;
  readonly background: string;
  readonly text: string;
  readonly muted: string;
  readonly accent: string;
  readonly secondary: string;
}

interface Skin {
  readonly id: string;
  readonly label: string;
  readonly dark: Palette;
  readonly light: Palette;
}

/** The workspace, settings previews and xterm all read these colours. */
export const SKINS = [
  {
    id: "graphite", label: "Графит",
    dark: {
      base: "#08080a", surface: "#141416", raised: "#212124", sidebar: "#121214", background: "#000000",
      text: "#efeff1", muted: "#b3b3bd", accent: "#ffa94d", secondary: "#ff739a",
    },
    light: {
      base: "#ededef", surface: "#ffffff", raised: "#f4f3f4", sidebar: "#e5e4e7", background: "#fbfbfc",
      text: "#202024", muted: "#585860", accent: "#924408", secondary: "#ac2352",
    },
  },
  {
    id: "ads", label: "ADS",
    dark: {
      base: "#18191A", surface: "#1F1F21", raised: "#242528", sidebar: "#1F1F21", background: "#1F1F21",
      text: "#CECFD2", muted: "#A9ABAF", accent: "#669DF1", secondary: "#8FB8F6",
    },
    light: {
      base: "#F8F8F8", surface: "#FFFFFF", raised: "#FFFFFF", sidebar: "#FFFFFF", background: "#FFFFFF",
      text: "#292A2E", muted: "#505258", accent: "#1868DB", secondary: "#1558BC",
    },
  },
  {
    id: "glass", label: "Синий",
    dark: {
      base: "#091322", surface: "#132236", raised: "#1d3048", sidebar: "#102039", background: "#0d131c",
      text: "#eff7ff", muted: "#afc3db", accent: "#7cb9ff", secondary: "#73d9f7",
    },
    light: {
      base: "#e4edf9", surface: "#f8fbff", raised: "#eef4fc", sidebar: "#d9e7fa", background: "#f9fcff",
      text: "#10243b", muted: "#455d77", accent: "#174eac", secondary: "#006480",
    },
  },
  {
    id: "emerald", label: "Изумруд",
    dark: {
      base: "#06100d", surface: "#0e1c18", raised: "#172b24", sidebar: "#0b1915", background: "#030806",
      text: "#e6f5ed", muted: "#a0beaf", accent: "#34d399", secondary: "#53cce5",
    },
    light: {
      base: "#e5f0ea", surface: "#f9fefa", raised: "#eff8f3", sidebar: "#d8eae0", background: "#fbfbfc",
      text: "#142b22", muted: "#415f53", accent: "#006044", secondary: "#00647b",
    },
  },
  {
    id: "amethyst", label: "Аметист",
    dark: {
      base: "#100b19", surface: "#1b1427", raised: "#2c203b", sidebar: "#191124", background: "#07050b",
      text: "#f4effd", muted: "#bfaed4", accent: "#bf9aff", secondary: "#f487d7",
    },
    light: {
      base: "#efeaf9", surface: "#fefbff", raised: "#f6f1fc", sidebar: "#e6def5", background: "#fdfbff",
      text: "#281937", muted: "#5e4f70", accent: "#6030ae", secondary: "#9b296e",
    },
  },
  {
    id: "steel", label: "Сталь",
    dark: {
      base: "#101419", surface: "#191f26", raised: "#242d36", sidebar: "#171e25", background: "#0a0c0f",
      text: "#edf2f6", muted: "#afbcca", accent: "#5ec8f2", secondary: "#b5e655",
    },
    light: {
      base: "#e8edf0", surface: "#fbfdff", raised: "#f0f4f6", sidebar: "#dae2e8", background: "#f7fafc",
      text: "#192632", muted: "#495865", accent: "#005783", secondary: "#456300",
    },
  },
  {
    id: "lagoon", label: "Лагуна",
    dark: {
      base: "#05151c", surface: "#0b222c", raised: "#15333d", sidebar: "#07202c", background: "#031017",
      text: "#e3fafa", muted: "#9bbfc8", accent: "#50ded9", secondary: "#ffc77f",
    },
    light: {
      base: "#dff0f1", surface: "#f6fefe", raised: "#e8f7f6", sidebar: "#cfe7ea", background: "#f7fcfc",
      text: "#10333c", muted: "#395b63", accent: "#005c65", secondary: "#935010",
    },
  },
  {
    id: "cherry", label: "Вишня",
    dark: {
      base: "#180d12", surface: "#26161d", raised: "#38212b", sidebar: "#211118", background: "#12090e",
      text: "#fff0f3", muted: "#d0aebc", accent: "#ff91aa", secondary: "#ffc38e",
    },
    light: {
      base: "#f7eaed", surface: "#fffbfc", raised: "#fbf1f4", sidebar: "#f1dce3", background: "#fffaf9",
      text: "#341821", muted: "#71505d", accent: "#9c1e49", secondary: "#934513",
    },
  },
  {
    id: "paper", label: "Бумага",
    dark: {
      base: "#181510", surface: "#24211a", raised: "#332e24", sidebar: "#211d16", background: "#100f0c",
      text: "#f7f0db", muted: "#c7bda8", accent: "#ead08c", secondary: "#98c8ac",
    },
    light: {
      base: "#efe8d8", surface: "#fffaf0", raised: "#f8f2e6", sidebar: "#e7ddc8", background: "#fffaf0",
      text: "#31291e", muted: "#625740", accent: "#763f17", secondary: "#345e4e",
    },
  },
] as const satisfies readonly Skin[];

export type UiTheme = typeof SKINS[number]["id"];
export const UI_THEMES = SKINS.map((skin) => skin.id);

export function skinOf(id: UiTheme): Skin {
  return SKINS.find((skin) => skin.id === id) ?? SKINS[0];
}

/** The preview follows the resolved colour scheme even while another skin is active. */
export function applySkin(node: HTMLElement, skin: Skin): void {
  node.dataset.theme = skin.id;
  for (const key of Object.keys(skin.dark) as (keyof Palette)[]) {
    node.style.setProperty(`--skin-${key}`, `light-dark(${skin.light[key]}, ${skin.dark[key]})`);
  }
}

const DARK_ANSI: ITheme = {
  black: "#1a1b1f", red: "#ff6b6b", green: "#4fd18b", yellow: "#f5c451",
  blue: "#6cb6ff", magenta: "#d38bff", cyan: "#4fd6d0", white: "#d4d6dc",
  brightBlack: "#92969f", brightRed: "#ff8a8a", brightGreen: "#7fe3ad", brightYellow: "#ffdc7a",
  brightBlue: "#9dceff", brightMagenta: "#e5b3ff", brightCyan: "#86e8e3", brightWhite: "#f5f6f8",
};

const LIGHT_ANSI: ITheme = {
  black: "#1d1f24", red: "#c8302f", green: "#136b45", yellow: "#835a05",
  blue: "#1f64c8", magenta: "#9a3fc0", cyan: "#006571", white: "#666b72",
  brightBlack: "#5c606b", brightRed: "#bf3736", brightGreen: "#147747", brightYellow: "#825709",
  brightBlue: "#2664bc", brightMagenta: "#8e39af", brightCyan: "#006d76", brightWhite: "#3a3d45",
};

/** The xterm palette of a skin in a resolved mode. */
export function terminalTheme(id: UiTheme, mode: UiMode): ITheme {
  const palette = skinOf(id)[mode];
  const alpha = mode === "dark" ? 0.3 : 0.22;
  return {
    ...(mode === "dark" ? DARK_ANSI : LIGHT_ANSI),
    foreground: palette.text,
    background: palette.background,
    cursor: palette.accent,
    cursorAccent: palette.background,
    selectionBackground: hexAlpha(palette.accent, alpha),
  };
}

function hexAlpha(hex: string, alpha: number): string {
  const value = Number.parseInt(hex.slice(1), 16);
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
}
