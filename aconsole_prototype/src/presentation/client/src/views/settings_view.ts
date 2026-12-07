/**
 * Settings view: show one agent profile and only the modes it can serve.
 *
 * The server owns the capability passport. This view never invents a mode:
 * a control is enabled only when the selected profile advertises the mode and
 * every protocol the mode needs is present. Disabled controls stay visible
 * with the concrete reason, so a missing Ingest or a native-only fallback is
 * explained before a profile can allocate a PTY.
 *
 * Selection keeps one current mode. Switching to a profile that cannot use
 * that mode drops it instead of carrying the old value into the next request;
 * the next request contains only the selected profile, its compatible mode,
 * and that profile's non-mode parameters.
 */

export const NATIVE_MODE = "native";

/** Modes the settings screen knows how to explain before a profile starts. */
export const APPROVAL_MODES = [
  "native",
  "auto-allow",
  "full-auto",
  "hooks",
  "stream-json",
] as const;

export type ApprovalMode = (typeof APPROVAL_MODES)[number];

const STANDARD_MODES: ReadonlySet<string> = new Set(APPROVAL_MODES);

const MODE_ORDER: readonly string[] = [...APPROVAL_MODES];

const MODE_LABELS: Readonly<Record<string, string>> = {
  native: "Native",
  "auto-allow": "Auto allow",
  "full-auto": "Full auto",
  hooks: "Hooks",
  "stream-json": "Stream JSON",
};

const MODE_PROTOCOLS: Readonly<Record<string, string>> = {
  "auto-allow": "approval_protocol",
  "full-auto": "approval_protocol",
  hooks: "hooks",
  "stream-json": "stream_json",
};

const MODE_ALIASES: Readonly<Record<string, string>> = {
  auto: "auto-allow",
  automatic: "auto-allow",
  "auto-approve": "auto-allow",
  allow: "auto-allow",
  yolo: "auto-allow",
  manual: "native",
  terminal: "native",
  "native-approval": "native",
  native_approval: "native",
  "native-only": "native",
  native_only: "native",
  hook: "hooks",
  "hooks-required": "hooks",
  hooks_required: "hooks",
  stream: "stream-json",
  stream_json: "stream-json",
  full_auto: "full-auto",
  fullauto: "full-auto",
};

const REQUIRED_POLICIES: ReadonlySet<string> = new Set([
  "required",
  "hook",
  "hooks",
  "hook-required",
  "hooks-required",
]);

const UNAVAILABLE_STATES: ReadonlySet<string> = new Set([
  "available:false",
  "disabled",
  "missing",
  "unavailable",
  "unready",
  "not-ready",
  "not_ready",
]);

const CAPABILITY_FIELDS = [
  "capabilities",
  "serverCapabilities",
  "server_capabilities",
  "capabilitySet",
  "capability_set",
] as const;

const MODE_FIELDS = [
  "supportedModes",
  "supported_modes",
  "modes",
  "approvalModes",
  "approval_modes",
] as const;

const DEFAULT_MODE_FIELDS = [
  "defaultMode",
  "default_mode",
  "selectedMode",
  "selected_mode",
  "approvalMode",
  "approval_mode",
  "mode",
] as const;

const PROTOCOL_FIELDS = ["protocols", "protocol"] as const;

const MISSING_PROTOCOL_FIELDS = [
  "missingProtocols",
  "missing_protocols",
  "missingCapabilities",
  "missing_capabilities",
] as const;

const NATIVE_ONLY_FIELDS = ["nativeOnly", "native_only", "nativeOnlyMode"] as const;

const HOOKS_REQUIRED_FIELDS = [
  "hooksRequired",
  "hooks_required",
  "requiresHooks",
  "requires_hooks",
] as const;

const HOOK_POLICY_FIELDS = [
  "hookPolicy",
  "hook_policy",
  "approvalPolicy",
  "approval_policy",
  "approvalMode",
  "approval_mode",
] as const;

const REQUIRED_CAPABILITY_FIELDS = [
  "requiredCapabilities",
  "required_capabilities",
] as const;

const AVAILABLE_FIELDS = ["available", "enabled", "isAvailable", "is_available"] as const;

const STATUS_FIELDS = ["status", "state"] as const;

const REASON_FIELDS = [
  "reason",
  "message",
  "safeMessage",
  "safe_message",
  "unavailableReason",
  "unavailable_reason",
] as const;

const PARAMETER_FIELDS = ["parameters", "params", "settings"] as const;

const PASSTHROUGH_PARAMETER_FIELDS = [
  "commandPath",
  "command_path",
  "argv",
  "args",
  "env",
  "envVars",
  "env_vars",
  "defaultTargetId",
  "default_target_id",
  "targetId",
  "target_id",
  "defaultModel",
  "default_model",
  "model",
] as const;

type RawRecord = Readonly<Record<string, unknown>>;

/** A capability passport as the settings service sends it. */
export interface AgentCapabilityView {
  readonly modes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly approvalModes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly approval_modes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly permissions?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly features?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly capabilities?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly protocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly missingProtocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly missing_protocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly nativeOnly?: boolean;
  readonly native_only?: boolean;
  readonly hooksRequired?: boolean;
  readonly hooks_required?: boolean;
  readonly reason?: string | null;
  readonly [key: string]: unknown;
}

/**
 * One profile row from the settings registry, tolerant to snake/camel case.
 *
 * `capabilities` is the authoritative server passport. It may be a flat name
 * list, a name/boolean map, or a structured capability object with `modes`,
 * `features`, `protocols`, and `missing_protocols`.
 */
export interface AgentProfileView {
  readonly id?: string;
  readonly profileId?: string;
  readonly profile_id?: string;
  readonly agentId?: string;
  readonly agent_id?: string;
  readonly agentKind?: string;
  readonly agent_kind?: string;
  readonly name?: string;
  readonly displayName?: string;
  readonly display_name?: string;
  readonly capabilities?: unknown;
  readonly serverCapabilities?: unknown;
  readonly server_capabilities?: unknown;
  readonly capabilitySet?: unknown;
  readonly capability_set?: unknown;
  readonly supportedModes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly supported_modes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly modes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly approvalModes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly approval_modes?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly protocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly missingProtocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly missing_protocols?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly nativeOnly?: boolean;
  readonly native_only?: boolean;
  readonly hooksRequired?: boolean;
  readonly hooks_required?: boolean;
  readonly requiresHooks?: boolean;
  readonly requires_hooks?: boolean;
  readonly hookPolicy?: unknown;
  readonly hook_policy?: unknown;
  readonly approvalPolicy?: unknown;
  readonly approval_policy?: unknown;
  readonly approvalMode?: unknown;
  readonly approval_mode?: unknown;
  readonly mode?: unknown;
  readonly defaultMode?: string | null;
  readonly default_mode?: string | null;
  readonly selectedMode?: string | null;
  readonly selected_mode?: string | null;
  readonly requiredCapabilities?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly required_capabilities?: readonly string[] | Readonly<Record<string, unknown>>;
  readonly available?: boolean;
  readonly enabled?: boolean;
  readonly isAvailable?: boolean;
  readonly is_available?: boolean;
  readonly status?: string;
  readonly state?: string;
  readonly reason?: string | null;
  readonly message?: string | null;
  readonly parameters?: Readonly<Record<string, unknown>>;
  readonly params?: Readonly<Record<string, unknown>>;
  readonly settings?: Readonly<Record<string, unknown>>;
  readonly [key: string]: unknown;
}

/** One rendered mode control and its refusal reason, if any. */
export interface AgentModeOption {
  readonly mode: string;
  readonly label: string;
  readonly disabled: boolean;
  readonly selected: boolean;
  readonly reason: string | null;
}

/** The settings update built from the current selection. */
export interface SettingsRequest {
  readonly profileId: string;
  readonly profile_id: string;
  readonly agentId: string;
  readonly agent_id: string;
  readonly mode: string;
  readonly approvalMode: string;
  readonly approval_mode: string;
  readonly capabilities: readonly string[];
  readonly parameters: Readonly<Record<string, unknown>>;
}

interface NormalizedProfile {
  readonly raw: AgentProfileView;
  readonly id: string;
  readonly name: string;
  readonly available: boolean;
  readonly reason: string | null;
  readonly nativeOnly: boolean;
  readonly hooksRequired: boolean;
  /** Everything the server advertises, before protocol filtering. */
  readonly advertisedModes: ReadonlySet<string>;
  readonly explicitModes: ReadonlySet<string>;
  readonly capabilities: readonly string[];
  readonly capabilityNames: ReadonlySet<string>;
  readonly protocols: ReadonlySet<string> | null;
  readonly missingProtocols: ReadonlySet<string>;
  readonly defaultMode: string | null;
  readonly parameters: Readonly<Record<string, unknown>>;
}

interface SelectionState {
  readonly profiles: readonly AgentProfileView[];
  readonly selectedId: string | null;
  readonly mode: string | null;
  readonly options: readonly AgentModeOption[];
  readonly request: SettingsRequest | null;
}

/**
 * Render the profile picker and the selected profile's mode controls.
 *
 * `selectedId` may change between calls. A mode that the new profile cannot
 * serve is removed before the controls are built; compatible modes survive.
 * The input profiles are only read, never sorted, disabled, or otherwise
 * mutated.
 */
export function renderProfiles(
  profiles: readonly AgentProfileView[],
  selectedId: string | null,
  root?: HTMLElement | null,
): void {
  sharedView(root).renderProfiles(profiles, selectedId);
}

/** Select a profile on the shared settings panel. */
export function selectProfile(
  profileId: string | null,
  root?: HTMLElement | null,
): boolean {
  return sharedView(root).selectProfile(profileId);
}

/** Select a mode on the shared settings panel. */
export function selectMode(
  mode: string,
  root?: HTMLElement | null,
): boolean {
  return sharedView(root).selectMode(mode);
}

/** Build the request for the current shared-panel selection. */
export function settingsRequest(
  root?: HTMLElement | null,
): SettingsRequest | null {
  return sharedView(root).request();
}

/** Alias for callers that name the request after the profile panel. */
export function profilesRequest(
  root?: HTMLElement | null,
): SettingsRequest | null {
  return sharedView(root).request();
}

/** Read the current shared-panel selection without mutating it. */
export function settingsSelection(
  root?: HTMLElement | null,
): SelectionState {
  return sharedView(root).selection();
}

/** All modes the server advertises for one profile. */
export function availableModes(profile: AgentProfileView): readonly string[] {
  return availableModesOf(normalizeProfile(profile));
}

/** Whether the profile can select `mode` without inventing a protocol. */
export function modeAllowed(
  profile: AgentProfileView,
  mode: string,
): boolean {
  const normalized = normalizeProfile(profile);
  const canonical = canonicalMode(mode);
  return canonical !== null && modeReason(normalized, canonical) === null;
}

/** Alias used by callers that phrase the question from the view's side. */
export function isModeAllowed(
  profile: AgentProfileView,
  mode: string,
): boolean {
  return modeAllowed(profile, mode);
}

/** Render-ready option list for one profile. */
export function profileModeOptions(
  profile: AgentProfileView,
  selectedMode: string | null = null,
): readonly AgentModeOption[] {
  const normalized = normalizeProfile(profile);
  const selected = canonicalMode(selectedMode);
  return modeUniverse([normalized]).map((mode) =>
    optionFor(normalized, mode, selected),
  );
}

/** Alias matching the short name used by other panels. */
export function modeOptions(
  profile: AgentProfileView,
  selectedMode: string | null = null,
): readonly AgentModeOption[] {
  return profileModeOptions(profile, selectedMode);
}

/**
 * Interactive settings panel bound to its root element.
 *
 * `renderProfiles` is the contract entry point. The class keeps the current
 * mode and builds a request only when that mode still belongs to the selected
 * profile. Unknown profile ids and incompatible mode choices are refused
 * without changing the visible selection.
 */
export class SettingsView {
  private readonly root: HTMLElement;

  private profilesValue: readonly AgentProfileView[] = [];

  private normalizedById = new Map<string, NormalizedProfile>();

  private selectedIdValue: string | null = null;

  private modeValue: string | null = null;

  private optionsValue: readonly AgentModeOption[] = [];

  private readonly handleClick = (event: Event): void => {
    const profileId = dataFromTarget(event.target, "profileId");
    if (profileId !== null) {
      this.selectProfile(profileId);
      return;
    }
    const mode = dataFromTarget(event.target, "mode");
    if (mode !== null) {
      this.selectMode(mode);
    }
  };

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
    const eventRoot = this.root as HTMLElement & {
      addEventListener?: (
        type: string,
        listener: (event: Event) => void,
      ) => void;
    };
    if (typeof eventRoot.addEventListener === "function") {
      eventRoot.addEventListener("click", this.handleClick);
    }
  }

  /** Profiles exactly as the last render received them. */
  get profiles(): readonly AgentProfileView[] {
    return this.profilesValue;
  }

  /** Stable id of the selected profile, or null. */
  get selectedId(): string | null {
    return this.selectedIdValue;
  }

  /** Alias matching the request field. */
  get selectedProfileId(): string | null {
    return this.selectedIdValue;
  }

  /** Currently selected mode, always compatible with the profile. */
  get selectedMode(): string | null {
    return this.modeValue;
  }

  /** Alias for consumers that name the mode control by its value. */
  get mode(): string | null {
    return this.modeValue;
  }

  /** The selected profile object from the last render input. */
  get selectedProfile(): AgentProfileView | null {
    if (this.selectedIdValue === null) {
      return null;
    }
    return this.normalizedById.get(this.selectedIdValue)?.raw ?? null;
  }

  /** Current mode options, including disabled controls and reasons. */
  get options(): readonly AgentModeOption[] {
    return this.optionsValue;
  }

  /** Modes the selected profile can actually use. */
  get modes(): readonly string[] {
    const profile = this.currentProfile();
    return profile === null ? [] : availableModesOf(profile);
  }

  /** Load profiles and select the id supplied by the caller. */
  loadProfiles(
    profiles: readonly AgentProfileView[],
    selectedId: string | null = this.selectedIdValue,
  ): void {
    this.renderProfiles(profiles, selectedId);
  }

  /** Short alias used by the other panel classes. */
  load(
    profiles: readonly AgentProfileView[],
    selectedId: string | null = this.selectedIdValue,
  ): void {
    this.renderProfiles(profiles, selectedId);
  }

  /**
   * Render the picker and the selected profile's modes.
   *
   * A selected id that is not in `profiles` renders an explicit no-selection
   * state. A stale mode is replaced by the profile's default mode, then by
   * native, then by the first mode the profile can serve.
   */
  renderProfiles(
    profiles: readonly AgentProfileView[],
    selectedId: string | null = this.selectedIdValue,
  ): void {
    this.profilesValue = [...profiles];
    this.normalizedById = normalizeProfiles(this.profilesValue);

    const selected =
      selectedId === null ? null : this.normalizedById.get(selectedId) ?? null;
    this.selectedIdValue = selected?.id ?? null;

    if (selected === null) {
      this.modeValue = null;
    } else {
      const current = canonicalMode(this.modeValue);
      if (current !== null && modeReason(selected, current) === null) {
        this.modeValue = current;
      } else {
        this.modeValue = preferredMode(selected);
      }
    }

    this.paint();
  }

  /** Alias for the same render operation. */
  render(
    profiles: readonly AgentProfileView[] = this.profilesValue,
    selectedId: string | null = this.selectedIdValue,
  ): void {
    this.renderProfiles(profiles, selectedId);
  }

  /**
   * Select a profile by stable id.
   *
   * An unknown id is refused and leaves the visible selection untouched.
   * Passing null clears the selection. When the current mode is incompatible
   * with the new profile it is removed before the next request can be built.
   */
  selectProfile(profileId: string | null): boolean {
    const id = text(profileId);
    if (id === null) {
      this.selectedIdValue = null;
      this.modeValue = null;
      this.paint();
      return true;
    }
    const selected = this.normalizedById.get(id);
    if (selected === undefined) {
      return false;
    }
    if (this.selectedIdValue === selected.id) {
      return true;
    }

    this.selectedIdValue = selected.id;
    const current = canonicalMode(this.modeValue);
    this.modeValue =
      current !== null && modeReason(selected, current) === null
        ? current
        : preferredMode(selected);
    this.paint();
    return true;
  }

  /** Alias for profile selection. */
  select(profileId: string | null): boolean {
    return this.selectProfile(profileId);
  }

  /**
   * Select a compatible mode.
   *
   * An unavailable or unknown mode is refused and the previous mode stays.
   */
  selectMode(mode: string): boolean {
    const selected = this.currentProfile();
    const canonical = canonicalMode(mode);
    if (selected === null || canonical === null) {
      return false;
    }
    if (modeReason(selected, canonical) !== null) {
      return false;
    }
    this.modeValue = canonical;
    this.paint();
    return true;
  }

  /** Alias for mode selection. */
  setMode(mode: string): boolean {
    return this.selectMode(mode);
  }

  /**
   * Build the settings request for the current selection.
   *
   * Returns null when there is no selected profile, no compatible mode, or an
   * explicit mode argument that the selected profile cannot serve. The old
   * incompatible mode is not copied into either `mode` or `parameters`.
   */
  request(mode: string | null = this.modeValue): SettingsRequest | null {
    const selected = this.currentProfile();
    if (selected === null) {
      return null;
    }
    const chosen = canonicalMode(mode);
    if (chosen === null || modeReason(selected, chosen) !== null) {
      return null;
    }
    return {
      profileId: selected.id,
      profile_id: selected.id,
      agentId: selected.id,
      agent_id: selected.id,
      mode: chosen,
      approvalMode: chosen,
      approval_mode: chosen,
      capabilities: availableModesOf(selected),
      parameters: parametersFor(selected),
    };
  }

  /** Alias for callers that name the operation after building. */
  buildRequest(mode: string | null = this.modeValue): SettingsRequest | null {
    return this.request(mode);
  }

  /** Alias for callers that name the operation after the settings panel. */
  settingsRequest(mode: string | null = this.modeValue): SettingsRequest | null {
    return this.request(mode);
  }

  /** Alias for callers that treat the request as their save payload. */
  saveRequest(mode: string | null = this.modeValue): SettingsRequest | null {
    return this.request(mode);
  }

  /** Alias for callers that prefer a `to*` name. */
  toRequest(mode: string | null = this.modeValue): SettingsRequest | null {
    return this.request(mode);
  }

  /** One read-only snapshot of the panel state. */
  selection(): SelectionState {
    return {
      profiles: this.profilesValue,
      selectedId: this.selectedIdValue,
      mode: this.modeValue,
      options: this.optionsValue,
      request: this.request(),
    };
  }

  private currentProfile(): NormalizedProfile | null {
    if (this.selectedIdValue === null) {
      return null;
    }
    return this.normalizedById.get(this.selectedIdValue) ?? null;
  }

  private paint(): void {
    const root = this.root;
    const owner = ownerDocumentOf(root);
    root.replaceChildren();
    root.dataset.view = "settings";
    root.dataset.profiles = String(this.profilesValue.length);
    root.dataset.selectedProfile = this.selectedIdValue ?? "";
    root.dataset.profileId = this.selectedIdValue ?? "";
    root.dataset.mode = this.modeValue ?? "";
    root.dataset.state = this.stateName();

    const profileList = createElement(owner, "div", "settings-profiles");
    profileList.dataset.count = String(this.profilesValue.length);
    if (this.profilesValue.length === 0) {
      const empty = createElement(owner, "p", "settings-empty");
      empty.textContent = "No agent profiles are configured.";
      profileList.append(empty);
    } else {
      for (const profile of this.normalizedById.values()) {
        profileList.append(profileNode(owner, profile, this.selectedIdValue));
      }
    }
    root.append(profileList);

    const selected = this.currentProfile();
    this.optionsValue =
      selected === null
        ? []
        : modeUniverse([...this.normalizedById.values()]).map((mode) =>
            optionFor(selected, mode, this.modeValue),
          );
    root.dataset.modes = this.modes.join(",");

    if (selected === null) {
      const hint = createElement(owner, "p", "settings-selection-hint");
      hint.textContent =
        this.profilesValue.length === 0
          ? "Add a profile before choosing an approval mode."
          : "Select an agent profile to see its available modes.";
      root.append(hint);
      return;
    }

    const modes = createElement(owner, "div", "settings-modes");
    modes.dataset.profileId = selected.id;
    modes.dataset.count = String(this.optionsValue.length);
    modes.dataset.selectedMode = this.modeValue ?? "";
    const heading = createElement(owner, "h3", "settings-modes-title");
    heading.textContent = `${selected.name} approval modes`;
    modes.append(heading);

    for (const option of this.optionsValue) {
      modes.append(modeNode(owner, option));
    }
    root.append(modes);

    if (selected.reason !== null) {
      const reason = createElement(owner, "p", "settings-profile-reason");
      reason.dataset.reason = selected.reason;
      reason.textContent = selected.reason;
      root.append(reason);
    }
  }

  private stateName(): string {
    if (this.profilesValue.length === 0) {
      return "empty";
    }
    const selected = this.currentProfile();
    if (selected === null) {
      return "no-selection";
    }
    return selected.available ? "ready" : "unavailable";
  }
}

const sharedViews = new WeakMap<HTMLElement, SettingsView>();

function sharedView(root?: HTMLElement | null): SettingsView {
  const target = requireRoot(root);
  let view = sharedViews.get(target);
  if (view === undefined) {
    view = new SettingsView(target);
    sharedViews.set(target, view);
  }
  return view;
}

function normalizeProfiles(
  profiles: readonly AgentProfileView[],
): Map<string, NormalizedProfile> {
  const result = new Map<string, NormalizedProfile>();
  for (const profile of profiles) {
    const normalized = normalizeProfile(profile);
    if (!result.has(normalized.id)) {
      result.set(normalized.id, normalized);
    }
  }
  return result;
}

function normalizeProfile(profile: AgentProfileView): NormalizedProfile {
  const raw = asRecord(profile) ?? {};
  const id =
    firstText(raw, ["profileId", "profile_id", "agentId", "agent_id", "id"]) ??
    firstText(raw, ["displayName", "display_name", "name"]) ??
    "profile";
  const name =
    firstText(raw, ["displayName", "display_name", "name", "agentId", "id"]) ??
    id;

  const capabilityValue = firstValue(raw, CAPABILITY_FIELDS);
  const nested = asRecord(capabilityValue);
  const structured = nested !== null && looksStructured(nested);
  const sources = structured ? nested : null;

  const capabilityValues: unknown[] = [];
  if (Array.isArray(capabilityValue) || typeof capabilityValue === "string") {
    capabilityValues.push(capabilityValue);
  } else if (nested !== null) {
    if (structured) {
      for (const field of [
        "features",
        "capabilities",
        "permissions",
        "modes",
        "approvalModes",
        "approval_modes",
      ]) {
        if (field in nested) {
          capabilityValues.push(nested[field]);
        }
      }
    } else {
      capabilityValues.push(nested);
    }
  }
  for (const field of ["features", "permissions"]) {
    if (field in raw) {
      capabilityValues.push(raw[field]);
    }
  }

  const capabilityNames = uniqueNames(
    capabilityValues.flatMap((value) => namesOf(value)),
  );

  const explicitModeValues: unknown[] = [];
  for (const field of MODE_FIELDS) {
    if (field in raw) {
      explicitModeValues.push(raw[field]);
    }
  }
  if (sources !== null) {
    for (const field of ["modes", "approvalModes", "approval_modes"]) {
      if (field in sources) {
        explicitModeValues.push(sources[field]);
      }
    }
  }
  const explicitModes = new Set(
    explicitModeValues
      .flatMap((value) => namesOf(value))
      .map((value) => canonicalMode(value))
      .filter((value): value is string => value !== null),
  );

  const capabilityModes = new Set(
    capabilityNames
      .map((value) => canonicalMode(value))
      .filter(
        (value): value is string =>
          value !== null && STANDARD_MODES.has(value),
      ),
  );

  const protocols = protocolsOf(raw, sources);
  const missingProtocols = new Set(
    [
      ...namesOf(firstValue(raw, MISSING_PROTOCOL_FIELDS)),
      ...(sources === null
        ? []
        : [
            ...namesOf(firstValue(sources, MISSING_PROTOCOL_FIELDS)),
          ]),
    ].map(normalizeProtocolToken),
  );

  const nativeOnly =
    firstBoolean(raw, NATIVE_ONLY_FIELDS) ??
    (sources === null ? null : firstBoolean(sources, NATIVE_ONLY_FIELDS)) ??
    capabilityNames.some((value) =>
      ["native-only", "native_only", "nativeonly"].includes(normalizeToken(value)),
    );

  const policy = firstValue(raw, HOOK_POLICY_FIELDS);
  const required = namesOf(firstValue(raw, REQUIRED_CAPABILITY_FIELDS))
    .map(normalizeToken);
  const policyText =
    typeof policy === "string" ? policy.trim().toLowerCase() : "";
  const hooksRequired =
    firstBoolean(raw, HOOKS_REQUIRED_FIELDS) ??
    (sources === null ? null : firstBoolean(sources, HOOKS_REQUIRED_FIELDS)) ??
    (REQUIRED_POLICIES.has(policyText) || required.includes("hooks"));

  const advertisedModes = advertisedModesOf(
    explicitModes,
    capabilityModes,
    capabilityValue !== undefined || explicitModeValues.length > 0,
  );

  const capabilityTokens = new Set(capabilityNames.map(normalizeToken));
  const missingRequired = namesOf(firstValue(raw, REQUIRED_CAPABILITY_FIELDS))
    .filter((value) => !capabilityTokens.has(normalizeToken(value)));
  const explicitUnavailable =
    firstBoolean(raw, AVAILABLE_FIELDS) === false ||
    UNAVAILABLE_STATES.has(normalizeToken(String(firstValue(raw, STATUS_FIELDS) ?? "")));
  const available = !explicitUnavailable && missingRequired.length === 0;
  const reason =
    firstText(raw, REASON_FIELDS) ??
    (missingRequired.length > 0
      ? `Profile is missing required capabilities: ${missingRequired.join(", ")}.`
      : explicitUnavailable
        ? "Profile is unavailable."
        : null);

  return {
    raw: profile,
    id,
    name,
    available,
    reason,
    nativeOnly,
    hooksRequired,
    advertisedModes,
    explicitModes,
    capabilities: capabilityNames.sort(compareText),
    capabilityNames: new Set(capabilityNames.map(normalizeToken)),
    protocols,
    missingProtocols,
    defaultMode: defaultModeOf(raw),
    parameters: parametersFromRaw(raw),
  };
}

function advertisedModesOf(
  explicitModes: ReadonlySet<string>,
  capabilityModes: ReadonlySet<string>,
  hasCapabilities: boolean,
): ReadonlySet<string> {
  let modes: Set<string>;
  if (explicitModes.size > 0) {
    if (capabilityModes.size === 0) {
      modes = new Set(explicitModes);
    } else {
      modes = new Set(
        [...explicitModes].filter((mode) => capabilityModes.has(mode)),
      );
    }
  } else if (capabilityModes.size > 0) {
    modes = new Set(capabilityModes);
  } else if (hasCapabilities) {
    modes = new Set();
  } else {
    // A legacy profile without a passport is still safe only on the native
    // path; no automatic mode is invented.
    modes = new Set([NATIVE_MODE]);
  }
  return modes;
}

function modeUniverse(
  profiles: readonly NormalizedProfile[],
): readonly string[] {
  const found = new Set<string>(MODE_ORDER);
  for (const profile of profiles) {
    for (const mode of profile.advertisedModes) {
      found.add(mode);
    }
    for (const mode of profile.explicitModes) {
      found.add(mode);
    }
  }
  const standard = MODE_ORDER.filter((mode) => found.has(mode));
  const custom = [...found]
    .filter((mode) => !STANDARD_MODES.has(mode))
    .sort(compareText);
  return [...standard, ...custom];
}

function availableModesOf(
  profile: NormalizedProfile,
): readonly string[] {
  return modeUniverse([profile]).filter(
    (mode) => modeReason(profile, mode) === null,
  );
}

function optionFor(
  profile: NormalizedProfile,
  mode: string,
  selectedMode: string | null,
): AgentModeOption {
  const reason = modeReason(profile, mode);
  return {
    mode,
    label: modeLabel(mode),
    disabled: reason !== null,
    selected: reason === null && selectedMode === mode,
    reason,
  };
}

function modeReason(
  profile: NormalizedProfile,
  mode: string,
): string | null {
  if (!profile.available) {
    return profile.reason ?? "Profile is unavailable.";
  }
  if (profile.nativeOnly && mode !== NATIVE_MODE) {
    return `${profile.name} is native-only; ${modeLabel(mode)} needs an approval protocol it does not expose.`;
  }
  if (!profile.advertisedModes.has(mode)) {
    if (profile.explicitModes.size > 0) {
      return `${profile.name} does not list ${modeLabel(mode)} in its supported modes.`;
    }
    return `${profile.name} does not advertise the ${modeLabel(mode)} capability.`;
  }
  const required = MODE_PROTOCOLS[mode];
  if (required !== undefined) {
    if (profile.missingProtocols.has(required)) {
      return `${modeLabel(mode)} requires ${required}, which ${profile.name} does not expose.`;
    }
    if (profile.protocols !== null && !profile.protocols.has(required)) {
      return `${modeLabel(mode)} requires ${required}, which ${profile.name} does not advertise.`;
    }
  }
  return null;
}

function preferredMode(profile: NormalizedProfile): string | null {
  const preferred = canonicalMode(profile.defaultMode);
  if (preferred !== null && modeReason(profile, preferred) === null) {
    return preferred;
  }
  if (modeReason(profile, NATIVE_MODE) === null) {
    return NATIVE_MODE;
  }
  const first = availableModesOf(profile)[0];
  return first ?? null;
}

function parametersFor(profile: NormalizedProfile): Readonly<Record<string, unknown>> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(profile.parameters)) {
    if (!isModeParameter(key)) {
      result[key] = value;
    }
  }
  return result;
}

function parametersFromRaw(raw: RawRecord): Readonly<Record<string, unknown>> {
  const source = asRecord(firstValue(raw, PARAMETER_FIELDS)) ?? {};
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(source)) {
    if (!isModeParameter(key)) {
      result[key] = value;
    }
  }
  for (const field of PASSTHROUGH_PARAMETER_FIELDS) {
    if (field in raw && !isModeParameter(field) && raw[field] !== undefined) {
      result[field] = raw[field];
    }
  }
  return result;
}

function isModeParameter(key: string): boolean {
  const token = key
    .replace(/([a-z0-9])([A-Z])/g, "$1-$2")
    .toLowerCase()
    .replace(/_/g, "-");
  return (
    token === "mode" ||
    token.startsWith("mode-") ||
    token.endsWith("-mode") ||
    token.includes("approval") ||
    token === "capabilities" ||
    token === "capability"
  );
}

function defaultModeOf(raw: RawRecord): string | null {
  return canonicalMode(firstText(raw, DEFAULT_MODE_FIELDS));
}

function protocolsOf(
  raw: RawRecord,
  sources: RawRecord | null,
): ReadonlySet<string> | null {
  const values = [
    ...namesOf(firstValue(raw, PROTOCOL_FIELDS)),
    ...(sources === null ? [] : namesOf(firstValue(sources, PROTOCOL_FIELDS))),
  ];
  if (values.length === 0) {
    return null;
  }
  return new Set(values.map(normalizeProtocolToken));
}

function looksStructured(record: RawRecord): boolean {
  return [
    "modes",
    "approvalModes",
    "approval_modes",
    "permissions",
    "features",
    "capabilities",
    "protocols",
    "missingProtocols",
    "missing_protocols",
    "nativeOnly",
    "native_only",
    "hooksRequired",
    "hooks_required",
  ].some((field) => field in record);
}

function profileNode(
  owner: Document,
  profile: NormalizedProfile,
  selectedId: string | null,
): HTMLElement {
  const card = createElement(owner, "button", "settings-profile");
  card.dataset.profileId = profile.id;
  card.dataset.selected = String(profile.id === selectedId);
  card.dataset.available = String(profile.available);
  card.dataset.nativeOnly = String(profile.nativeOnly);
  card.dataset.hooksRequired = String(profile.hooksRequired);
  card.tabIndex = profile.id === selectedId ? 0 : -1;

  const name = createElement(owner, "span", "settings-profile-name");
  name.textContent = profile.name;
  card.append(name);

  const state = createElement(owner, "span", "settings-profile-state");
  state.textContent = profile.available ? "available" : "unavailable";
  state.dataset.available = String(profile.available);
  card.append(state);

  const modes = createElement(owner, "span", "settings-profile-modes");
  modes.dataset.modes = availableModesOf(profile).join(",");
  modes.textContent = availableModesOf(profile).length === 0
    ? "No approval modes"
    : availableModesOf(profile).map(modeLabel).join(", ");
  card.append(modes);

  const capabilities = createElement(
    owner,
    "span",
    "settings-profile-capabilities",
  );
  capabilities.dataset.capabilities = profile.capabilities.join(",");
  for (const capability of profile.capabilities) {
    const chip = createElement(owner, "span", "settings-capability");
    chip.dataset.capability = capability;
    chip.textContent = capability;
    capabilities.append(chip);
  }
  card.append(capabilities);

  if (profile.reason !== null) {
    const reason = createElement(owner, "span", "settings-profile-reason");
    reason.dataset.reason = profile.reason;
    reason.textContent = profile.reason;
    card.append(reason);
  }
  return card;
}

function modeNode(owner: Document, option: AgentModeOption): HTMLButtonElement {
  const button = owner.createElement("button");
  button.type = "button";
  button.className = "settings-mode";
  button.dataset.mode = option.mode;
  button.dataset.disabled = String(option.disabled);
  button.dataset.selected = String(option.selected);
  button.dataset.reason = option.reason ?? "";
  button.disabled = option.disabled;
  button.tabIndex = option.disabled ? -1 : 0;
  button.setAttribute("aria-disabled", String(option.disabled));
  if (option.reason !== null) {
    button.title = option.reason;
  }

  const label = createElement(owner, "span", "settings-mode-label");
  label.textContent = option.label;
  button.append(label);

  if (option.reason !== null) {
    const reason = createElement(owner, "span", "settings-mode-reason");
    reason.dataset.reason = option.reason;
    reason.textContent = option.reason;
    button.append(reason);
  }
  return button;
}

function createElement(
  owner: Document,
  tag: string,
  className: string,
): HTMLElement {
  const node = owner.createElement(tag);
  node.className = className;
  return node;
}

function modeLabel(mode: string): string {
  return MODE_LABELS[mode] ?? mode;
}

function canonicalMode(value: unknown): string | null {
  const raw = text(value);
  if (raw === null) {
    return null;
  }
  const key = normalizeToken(raw);
  return MODE_ALIASES[key] ?? key;
}

function normalizeToken(value: string): string {
  return value.trim().toLowerCase().replace(/_/g, "-");
}

function normalizeProtocolToken(value: string): string {
  return value.trim().toLowerCase().replace(/-/g, "_");
}

function namesOf(value: unknown): string[] {
  if (value === null || value === undefined) {
    return [];
  }
  if (typeof value === "string") {
    const item = text(value);
    return item === null ? [] : [item];
  }
  if (Array.isArray(value)) {
    return value
      .map((entry) => text(entry))
      .filter((entry): entry is string => entry !== null);
  }
  const record = asRecord(value);
  if (record !== null) {
    return Object.entries(record)
      .filter(([, enabled]) => truthy(enabled))
      .map(([key]) => key);
  }
  return [];
}

function uniqueNames(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    const item = text(value);
    if (item === null) {
      continue;
    }
    const key = normalizeToken(item);
    if (!seen.has(key)) {
      seen.add(key);
      result.push(item);
    }
  }
  return result;
}

function truthy(value: unknown): boolean {
  if (value === null || value === undefined) {
    return false;
  }
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number") {
    return value !== 0;
  }
  if (typeof value === "string") {
    return !["", "0", "false", "no", "off", "disabled", "unavailable"].includes(
      value.trim().toLowerCase(),
    );
  }
  return Boolean(value);
}

function firstValue(
  record: RawRecord,
  fields: readonly string[],
): unknown {
  for (const field of fields) {
    if (field in record && record[field] !== undefined) {
      return record[field];
    }
  }
  return undefined;
}

function firstText(
  record: RawRecord,
  fields: readonly string[],
): string | null {
  return text(firstValue(record, fields));
}

function firstBoolean(
  record: RawRecord,
  fields: readonly string[],
): boolean | null {
  const value = firstValue(record, fields);
  if (value === undefined || value === null) {
    return null;
  }
  return truthy(value);
}

function text(value: unknown): string | null {
  if (typeof value !== "string") {
    return null;
  }
  const stripped = value.trim();
  return stripped.length === 0 ? null : stripped;
}

function asRecord(value: unknown): RawRecord | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return null;
  }
  return value as RawRecord;
}

function compareText(left: string, right: string): number {
  return left.localeCompare(right);
}

interface EventNode extends Node {
  readonly dataset?: Record<string, string | undefined>;
}

function dataFromTarget(target: EventTarget | null, name: string): string | null {
  let node = target as EventNode | null;
  while (node !== null) {
    const value = node.dataset?.[name];
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
    node = (node.parentElement as EventNode | null | undefined) ?? null;
  }
  return null;
}

function defaultSettingsRoot(): HTMLElement | null {
  if (typeof document === "undefined") {
    return null;
  }
  return document.querySelector<HTMLElement>(
    "[data-settings], #settings, #app",
  );
}

function requireRoot(value: HTMLElement | null | undefined): HTMLElement {
  if (value !== null && value !== undefined) {
    return value;
  }
  const found = defaultSettingsRoot();
  if (found !== null) {
    return found;
  }
  throw new Error("settings view needs a root element");
}

function ownerDocumentOf(root: HTMLElement): Document {
  const owner = root.ownerDocument;
  if (owner !== null && owner !== undefined) {
    return owner;
  }
  if (typeof document !== "undefined") {
    return document;
  }
  throw new Error("settings view needs an owner document");
}
