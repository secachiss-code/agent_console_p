import { describe, expect, it } from "vitest";
import { DEFAULT_UI_PREFS, parseUiPrefs, resolveMode, UI_THEMES } from "../src/store/ui_prefs";
import { SKINS, terminalTheme } from "../src/ui/skins";

describe("interface preferences", () => {
  it("default to cards, full glass and the system's motion", () => {
    expect(parseUiPrefs(null)).toEqual(DEFAULT_UI_PREFS);
    expect(DEFAULT_UI_PREFS).toEqual({ cliInterface: "unified", layout: "cards", density: "normal", glass: "full", motion: "system", theme: "graphite", mode: "dark" });
  });

  it("carry the skin of 0.2.28 into the layout", () => {
    expect(parseUiPrefs(null, "panels").layout).toBe("panels");
    expect(parseUiPrefs(null, "cards").layout).toBe("cards");
    expect(parseUiPrefs(null, "bogus").layout).toBe("cards");
  });

  it("prefer a saved layout to the old skin and drop unknown values", () => {
    expect(parseUiPrefs({ layout: "cards" }, "panels").layout).toBe("cards");
    expect(parseUiPrefs({ density: "tiny", glass: "reduced", motion: "reduced" })).toEqual({
      cliInterface: "unified", layout: "cards", density: "normal", glass: "reduced", motion: "reduced", theme: "graphite", mode: "dark",
    });
  });

  it("keeps the CLI interface preference", () => {
    expect(parseUiPrefs({ cliInterface: "native" }).cliInterface).toBe("native");
    expect(parseUiPrefs({ cliInterface: "invalid" }).cliInterface).toBe("unified");
  });

  it("keep the chosen skin and fall back to graphite", () => {
    expect(parseUiPrefs({ theme: "glass" }).theme).toBe("glass");
    expect(parseUiPrefs({ theme: "neon" }).theme).toBe("graphite");
    expect(parseUiPrefs({ theme: "amethyst" }).theme).toBe("amethyst");
  });

  it("keep the chosen mode and resolve it", () => {
    expect(parseUiPrefs({ mode: "light" }).mode).toBe("light");
    expect(parseUiPrefs({ mode: "sepia" }).mode).toBe("dark");
    expect(resolveMode("light")).toBe("light");
    expect(resolveMode("dark")).toBe("dark");
    expect(["light", "dark"]).toContain(resolveMode("system"));
  });
});

function luminance(hex: string): number {
  const linear = (offset: number) => {
    const channel = Number.parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
  };
  return .2126 * linear(1) + .7152 * linear(3) + .0722 * linear(5);
}

describe("skins", () => {
  for (const skin of SKINS) {
    for (const mode of ["dark", "light"] as const) {
      it(`keeps ${skin.id} readable in ${mode} mode and matches the terminal`, () => {
        const palette = skin[mode];
        expect(parseUiPrefs({ theme: skin.id }).theme).toBe(skin.id);
        expect(terminalTheme(skin.id, mode)).toMatchObject({
          background: palette.background, foreground: palette.text, cursor: palette.accent,
        });
        for (const ink of [palette.text, palette.muted, palette.accent, palette.secondary]) {
          for (const surface of [palette.base, palette.surface, palette.raised, palette.sidebar, palette.background]) {
            const a = luminance(ink);
            const b = luminance(surface);
            const ratio = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
            expect(ratio, `${ink} on ${surface}`).toBeGreaterThanOrEqual(4.5);
          }
        }
      });
    }
  }

  it("offer every theme once and give the console its background and accent", () => {
    expect(new Set(UI_THEMES).size).toBe(SKINS.length);
    expect(UI_THEMES).toHaveLength(9);
    expect(parseUiPrefs({ theme: "ads" }).theme).toBe("ads");
    const graphite = terminalTheme("graphite", "dark");
    expect(graphite.background).toBe("#000000");
    expect(graphite.cursor).toBe("#ffa94d");
    expect(terminalTheme("emerald", "light").background).toBe("#fbfbfc");
    expect(terminalTheme("steel", "light").selectionBackground).toBe("rgba(0, 87, 131, 0.22)");
  });
});
