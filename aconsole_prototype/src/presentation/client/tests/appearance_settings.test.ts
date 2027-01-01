// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { resetUiPrefsForTests, setUiPrefs, UI_PREFS_KEY, uiPrefs, watchUiPrefs } from "../src/store/ui_prefs";
import { appearanceView, syncAppearance } from "../src/views/appearance_settings";

describe("appearance controls", () => {
  beforeEach(() => { localStorage.clear(); resetUiPrefsForTests(); document.body.replaceChildren(); });
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it("updates existing controls without replacing the focused element or unrelated state", () => {
    const host = document.createElement("div");
    document.body.append(host);
    host.append(...appearanceView(document));
    const input = document.createElement("textarea");
    input.value = "draft";
    document.body.append(input);
    const stop = watchUiPrefs((prefs) => { syncAppearance(host, prefs); });
    const matte = host.querySelector<HTMLButtonElement>('[data-pref="glass"] [data-value="reduced"]')!;
    matte.focus(); matte.click();
    expect(uiPrefs().glass).toBe("reduced");
    expect(matte.getAttribute("aria-checked")).toBe("true");
    expect(document.activeElement).toBe(matte);
    expect(input.value).toBe("draft");
    setUiPrefs({ glass: "full", theme: "ads" });
    expect(matte.getAttribute("aria-checked")).toBe("false");
    expect(host.querySelector('[data-pref="theme"] [data-value="ads"]')?.getAttribute("aria-checked")).toBe("true");
    stop();
  });

  it("reports external updates and storage failures without losing in-memory choices", () => {
    const reasons: string[] = [];
    const stop = watchUiPrefs((_prefs, reason) => { reasons.push(reason); });
    localStorage.setItem(UI_PREFS_KEY, JSON.stringify({ theme: "ads", glass: "reduced" }));
    window.dispatchEvent(new StorageEvent("storage", { key: UI_PREFS_KEY }));
    expect(uiPrefs().theme).toBe("ads");
    expect(reasons.at(-1)).toBe("external");
    vi.stubGlobal("localStorage", { setItem: () => { throw new Error("denied"); }, getItem: () => null });
    setUiPrefs({ glass: "full" });
    expect(uiPrefs().glass).toBe("full");
    expect(reasons.at(-1)).toBe("storage-error");
    const count = reasons.length;
    setUiPrefs({ glass: "full" });
    expect(reasons).toHaveLength(count);
    stop();
  });
});

describe("appearance dialog lifecycle", () => {
  beforeEach(() => { localStorage.clear(); resetUiPrefsForTests(); document.body.replaceChildren(); });
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

  it("restores only its changed appearance fields and protects a newer external choice", async () => {
    const { SettingsMenu } = await import("../src/views/settings_menu");
    const client = { request: async () => ({ settings: {}, rules: [], log: [], guards: [], agents: [] }) };
    const menu = new SettingsMenu(null, document.body, client as never);
    await menu.open("appearance");
    const glass = document.querySelector<HTMLButtonElement>('[data-pref="glass"] [data-value="reduced"]')!;
    glass.click();
    setUiPrefs({ cliInterface: "native" });
    document.querySelector<HTMLButtonElement>('[data-action="restore-appearance"]')!.click();
    expect(uiPrefs().glass).toBe("full");
    expect(uiPrefs().cliInterface).toBe("native");
    glass.click();
    localStorage.setItem(UI_PREFS_KEY, JSON.stringify({ ...uiPrefs(), theme: "ads" }));
    window.dispatchEvent(new StorageEvent("storage", { key: UI_PREFS_KEY }));
    const restore = document.querySelector<HTMLButtonElement>('[data-action="restore-appearance"]')!;
    expect(restore.disabled).toBe(true);
    expect(document.querySelector(".settings-status")?.textContent).toContain("другом окне");
    restore.click();
    expect(uiPrefs().theme).toBe("ads");
    expect(uiPrefs().glass).toBe("reduced");
    menu.dispose();
  });
});
