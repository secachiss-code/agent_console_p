import { describe, expect, it } from "vitest";

import {
  APPROVAL_MODES,
  NATIVE_MODE,
  SettingsView,
  availableModes,
  isModeAllowed,
  modeAllowed,
  modeOptions,
  profileModeOptions,
  renderProfiles,
  selectMode,
  selectProfile,
  settingsRequest,
  settingsSelection,
  type AgentProfileView,
} from "../../src/views/settings_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  href = "";

  type = "";

  disabled = false;

  title = "";

  private ownText = "";

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  get textContent(): string {
    return this.ownText + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value: string) {
    this.ownText = String(value);
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    this.children.length = 0;
    this.children.push(...nodes);
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = String(value);
  }

  getAttribute(name: string): string | null {
    return this.attributes[name] ?? null;
  }
}

class FakeDocument {
  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }
}

function rootElement(): FakeElement {
  return new FakeDocument().createElement("div");
}

function asRoot(element: FakeElement): HTMLElement {
  return element as unknown as HTMLElement;
}

function descendants(element: FakeElement): FakeElement[] {
  const found: FakeElement[] = [];
  for (const child of element.children) {
    found.push(child, ...descendants(child));
  }
  return found;
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) =>
    node.className.split(/\s+/).includes(name),
  );
}

function modeNodes(root: FakeElement): FakeElement[] {
  return byClass(root, "settings-mode");
}

function modeNode(root: FakeElement, mode: string): FakeElement {
  const found = modeNodes(root).find((node) => node.dataset.mode === mode);
  if (found === undefined) {
    throw new Error(`No mode control ${mode}`);
  }
  return found;
}

function enabledModes(root: FakeElement): string[] {
  return modeNodes(root)
    .filter((node) => node.disabled === false)
    .map((node) => node.dataset.mode ?? "");
}

const HOOK_PROFILE = "profile-claude-hooks";
const CURSOR_PROFILE = "profile-cursor-native";

function profiles(): readonly AgentProfileView[] {
  const hook: AgentProfileView = Object.freeze({
    profile_id: HOOK_PROFILE,
    name: "Claude with hooks",
    capabilities: Object.freeze([
      "native",
      "auto-allow",
      "hooks",
      "approval_protocol",
      "statusline",
    ]),
    supported_modes: Object.freeze(["native", "auto-allow", "hooks"]),
    default_mode: "auto-allow",
    hooks_required: true,
    parameters: Object.freeze({
      command_path: "/usr/bin/claude",
      default_model: "sonnet",
      approval_mode: "auto-allow",
    }),
  });
  const cursor: AgentProfileView = Object.freeze({
    profile_id: CURSOR_PROFILE,
    name: "Cursor native",
    capabilities: Object.freeze([
      "native",
      "native_approval",
      "screen_fallback",
      "limits",
    ]),
    supported_modes: Object.freeze(["native"]),
    // A stale default from the registry must not survive the projection.
    default_mode: "auto-allow",
    native_only: true,
    parameters: Object.freeze({
      command_path: "/usr/bin/cursor",
      mode: "auto-allow",
      env: Object.freeze({ TERM: "xterm-256color" }),
    }),
  });
  return Object.freeze([hook, cursor]);
}

describe("W15 agent profile capabilities", () => {
  it("renders the selected profile modes from server capabilities and explains disabled modes", () => {
    const input = profiles();
    const before = JSON.stringify(input);
    const root = rootElement();
    const view = new SettingsView(asRoot(root));

    view.renderProfiles(input, HOOK_PROFILE);

    expect(root.dataset.view).toBe("settings");
    expect(root.dataset.state).toBe("ready");
    expect(root.dataset.profiles).toBe("2");
    expect(root.dataset.selectedProfile).toBe(HOOK_PROFILE);
    expect(root.dataset.mode).toBe("auto-allow");

    expect(view.selectedProfileId).toBe(HOOK_PROFILE);
    expect(view.selectedMode).toBe("auto-allow");
    expect(view.modes).toEqual(["native", "auto-allow", "hooks"]);

    const cards = byClass(root, "settings-profile");
    expect(cards).toHaveLength(2);
    expect(cards.map((card) => card.dataset.profileId)).toEqual([
      HOOK_PROFILE,
      CURSOR_PROFILE,
    ]);
    expect(cards[0]!.dataset.selected).toBe("true");
    expect(cards[0]!.dataset.hooksRequired).toBe("true");
    expect(cards[1]!.dataset.nativeOnly).toBe("true");
    expect(cards[1]!.dataset.available).toBe("true");

    expect(enabledModes(root)).toEqual(["native", "auto-allow", "hooks"]);
    expect(modeNode(root, "native").disabled).toBe(false);
    expect(modeNode(root, "auto-allow").disabled).toBe(false);
    expect(modeNode(root, "auto-allow").dataset.selected).toBe("true");
    expect(modeNode(root, "hooks").disabled).toBe(false);
    expect(modeNode(root, "stream-json").disabled).toBe(true);
    expect(modeNode(root, "stream-json").dataset.disabled).toBe("true");
    expect(modeNode(root, "stream-json").dataset.reason).toMatch(
      /does not (list|advertise)/,
    );
    expect(byClass(modeNode(root, "stream-json"), "settings-mode-reason")[0]!
      .textContent).toContain("Stream JSON");

    // Capability chips expose the server passport, not the global mode list.
    const capabilities = byClass(root, "settings-profile-capabilities");
    expect(capabilities[0]!.dataset.capabilities).toContain("hooks");
    expect(capabilities[1]!.dataset.capabilities).toContain("screen_fallback");
    expect(capabilities[1]!.dataset.capabilities).not.toContain("auto-allow");

    // Rendering only reads the settings input.
    expect(JSON.stringify(input)).toBe(before);
    expect(input[0]!.capabilities).toEqual([
      "native",
      "auto-allow",
      "hooks",
      "approval_protocol",
      "statusline",
    ]);
  });

  it("drops an incompatible mode when switching to a native-only profile and never sends it", () => {
    const input = profiles();
    const root = rootElement();
    const view = new SettingsView(asRoot(root));
    view.renderProfiles(input, HOOK_PROFILE);

    expect(view.selectedMode).toBe("auto-allow");
    expect(view.request()).toMatchObject({
      profile_id: HOOK_PROFILE,
      mode: "auto-allow",
      approval_mode: "auto-allow",
    });
    expect(view.request()?.parameters).toMatchObject({
      command_path: "/usr/bin/claude",
      default_model: "sonnet",
    });
    expect(view.request()?.parameters).not.toHaveProperty("approval_mode");

    // Switch to Cursor: only the native mode is admissible.
    expect(view.selectProfile(CURSOR_PROFILE)).toBe(true);
    expect(view.selectedProfileId).toBe(CURSOR_PROFILE);
    expect(view.selectedMode).toBe(NATIVE_MODE);
    expect(view.modes).toEqual([NATIVE_MODE]);
    expect(enabledModes(root)).toEqual([NATIVE_MODE]);
    expect(modeNode(root, NATIVE_MODE).dataset.selected).toBe("true");
    expect(modeNode(root, "auto-allow").disabled).toBe(true);
    expect(modeNode(root, "auto-allow").dataset.reason).toContain("native-only");
    expect(modeNode(root, "hooks").disabled).toBe(true);

    const request = view.request();
    expect(request).toMatchObject({
      profile_id: CURSOR_PROFILE,
      profileId: CURSOR_PROFILE,
      agent_id: CURSOR_PROFILE,
      mode: NATIVE_MODE,
      approval_mode: NATIVE_MODE,
      approvalMode: NATIVE_MODE,
    });
    expect(request?.capabilities).toEqual([NATIVE_MODE]);
    expect(request?.parameters).toEqual({
      command_path: "/usr/bin/cursor",
      env: { TERM: "xterm-256color" },
    });

    // The previous incompatible mode and the previous profile are gone.
    const serialized = JSON.stringify(request);
    expect(serialized).not.toContain("auto-allow");
    expect(serialized).not.toContain(HOOK_PROFILE);
    expect(view.request("auto-allow")).toBeNull();

    // Direct attempts to keep the old mode are refused without a repaint.
    const image = root.textContent;
    expect(view.selectMode("auto-allow")).toBe(false);
    expect(view.selectMode("hooks")).toBe(false);
    expect(view.selectedMode).toBe(NATIVE_MODE);
    expect(root.textContent).toBe(image);

    // A compatible mode survives switching between profiles.
    expect(view.selectProfile(HOOK_PROFILE)).toBe(true);
    expect(view.selectedMode).toBe(NATIVE_MODE);
    expect(view.selectMode("hooks")).toBe(true);
    expect(view.selectProfile(CURSOR_PROFILE)).toBe(true);
    expect(view.selectedMode).toBe(NATIVE_MODE);
    expect(JSON.stringify(view.request())).not.toContain("hooks");
  });

  it("switches profiles through the contract entry point without keeping the old mode", () => {
    const input = profiles();
    const root = rootElement();

    renderProfiles(input, HOOK_PROFILE, asRoot(root));
    expect(settingsRequest(asRoot(root))?.mode).toBe("auto-allow");

    renderProfiles(input, CURSOR_PROFILE, asRoot(root));
    const selection = settingsSelection(asRoot(root));
    expect(selection.selectedId).toBe(CURSOR_PROFILE);
    expect(selection.mode).toBe(NATIVE_MODE);
    expect(selection.request).toMatchObject({
      profile_id: CURSOR_PROFILE,
      mode: NATIVE_MODE,
    });
    expect(JSON.stringify(selection.request)).not.toContain("auto-allow");
    expect(settingsRequest(asRoot(root))?.capabilities).toEqual([NATIVE_MODE]);

    expect(selectProfile(HOOK_PROFILE, asRoot(root))).toBe(true);
    expect(selectMode("hooks", asRoot(root))).toBe(true);
    expect(settingsRequest(asRoot(root))?.mode).toBe("hooks");
    expect(selectProfile(CURSOR_PROFILE, asRoot(root))).toBe(true);
    expect(settingsRequest(asRoot(root))?.mode).toBe(NATIVE_MODE);
    expect(JSON.stringify(settingsRequest(asRoot(root)))).not.toContain("hooks");
  });

  it("refuses unknown profiles, clears selection, and keeps capabilities pure", () => {
    const input = profiles();
    const root = rootElement();
    const view = new SettingsView(asRoot(root));
    view.renderProfiles(input, HOOK_PROFILE);

    const image = root.textContent;
    expect(view.selectProfile("profile-missing")).toBe(false);
    expect(view.selectedProfileId).toBe(HOOK_PROFILE);
    expect(root.textContent).toBe(image);

    expect(view.selectProfile(null)).toBe(true);
    expect(view.selectedProfileId).toBeNull();
    expect(view.selectedMode).toBeNull();
    expect(view.request()).toBeNull();
    expect(root.dataset.state).toBe("no-selection");
    expect(byClass(root, "settings-selection-hint")).toHaveLength(1);
    expect(modeNodes(root)).toEqual([]);

    const hook = input[0]!;
    const cursor = input[1]!;
    expect(availableModes(hook)).toEqual(["native", "auto-allow", "hooks"]);
    expect(availableModes(cursor)).toEqual([NATIVE_MODE]);
    expect(modeAllowed(hook, "hooks")).toBe(true);
    expect(modeAllowed(cursor, "auto-allow")).toBe(false);
    expect(isModeAllowed(cursor, "native")).toBe(true);

    const option = profileModeOptions(cursor, NATIVE_MODE).find(
      (candidate) => candidate.mode === "auto-allow",
    );
    expect(option).toMatchObject({
      disabled: true,
      selected: false,
      mode: "auto-allow",
    });
    expect(option?.reason).toContain("native-only");
    expect(modeOptions(hook).find((candidate) => candidate.mode === "hooks"))
      .toMatchObject({ disabled: false, reason: null });
    expect(APPROVAL_MODES).toContain("native");
    expect(APPROVAL_MODES).toContain("auto-allow");
  });

  it("disables a mode whose protocol is missing and reads a capability map", () => {
    const missingProtocol: AgentProfileView = {
      profile_id: "profile-hooks-missing",
      name: "Hooks without approval protocol",
      capabilities: ["native", "auto-allow", "hooks"],
      supported_modes: ["native", "auto-allow", "hooks"],
      missing_protocols: ["approval_protocol"],
    };
    expect(availableModes(missingProtocol)).toEqual(["native", "hooks"]);
    const auto = profileModeOptions(missingProtocol).find(
      (candidate) => candidate.mode === "auto-allow",
    );
    expect(auto).toMatchObject({ disabled: true });
    expect(auto?.reason).toContain("approval_protocol");

    const withoutHooks: AgentProfileView = {
      ...missingProtocol,
      missing_protocols: [],
      protocols: ["approval_protocol"],
    };
    expect(modeAllowed(withoutHooks, "auto-allow")).toBe(true);
    expect(modeAllowed(withoutHooks, "hooks")).toBe(false);
    expect(
      profileModeOptions(withoutHooks).find(
        (candidate) => candidate.mode === "hooks",
      )?.reason,
    ).toContain("hooks");

    const capabilityMap: AgentProfileView = {
      profile_id: "profile-map",
      name: "Map profile",
      capabilities: { native: true, "auto-allow": true, limits: false },
      supported_modes: ["native", "auto-allow"],
    };
    expect(availableModes(capabilityMap)).toEqual(["native", "auto-allow"]);
  });

  it("renders an explicit empty state for no profiles", () => {
    const root = rootElement();
    const view = new SettingsView(asRoot(root));

    view.renderProfiles([], null);

    expect(root.dataset.state).toBe("empty");
    expect(root.dataset.profiles).toBe("0");
    expect(root.dataset.mode).toBe("");
    expect(byClass(root, "settings-empty")).toHaveLength(1);
    expect(byClass(root, "settings-empty")[0]!.textContent).toBe(
      "No agent profiles are configured.",
    );
    expect(byClass(root, "settings-profile")).toEqual([]);
    expect(modeNodes(root)).toEqual([]);
    expect(view.request()).toBeNull();
  });
});
