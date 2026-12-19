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

describe("skins", () => {
  it("offer every theme once and give the console its background and accent", () => {
    expect(SKINS.map((skin) => skin.id)).toEqual(UI_THEMES);
    const graphite = terminalTheme("graphite", "dark");
    expect(graphite.background).toBe("#000000");
    expect(graphite.cursor).toBe("#ffa94d");
    expect(terminalTheme("emerald", "light").background).toBe("#fbfbfc");
    expect(terminalTheme("steel", "light").selectionBackground).toBe("rgba(10, 132, 193, 0.22)");
  });
});
