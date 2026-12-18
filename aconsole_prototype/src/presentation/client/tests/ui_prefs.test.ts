import { describe, expect, it } from "vitest";
import { DEFAULT_UI_PREFS, parseUiPrefs } from "../src/store/ui_prefs";

describe("interface preferences", () => {
  it("default to cards, full glass and the system's motion", () => {
    expect(parseUiPrefs(null)).toEqual(DEFAULT_UI_PREFS);
    expect(DEFAULT_UI_PREFS).toEqual({ layout: "cards", density: "normal", glass: "full", motion: "system" });
  });

  it("carry the skin of 0.2.28 into the layout", () => {
    expect(parseUiPrefs(null, "panels").layout).toBe("panels");
    expect(parseUiPrefs(null, "cards").layout).toBe("cards");
    expect(parseUiPrefs(null, "bogus").layout).toBe("cards");
  });

  it("prefer a saved layout to the old skin and drop unknown values", () => {
    expect(parseUiPrefs({ layout: "cards" }, "panels").layout).toBe("cards");
    expect(parseUiPrefs({ density: "tiny", glass: "reduced", motion: "reduced" })).toEqual({
      layout: "cards", density: "normal", glass: "reduced", motion: "reduced",
    });
  });
});
