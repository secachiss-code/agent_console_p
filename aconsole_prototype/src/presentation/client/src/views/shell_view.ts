import { DocumentPanel } from "./document_panel";
import { UsagePanel } from "./usage_panel";
import type { UsageSlice } from "./usage_report_model";
import { icon } from "../ui/icons";
import { attachSegmentThumb } from "../ui/glass";
import { SessionStore } from "../store/session_store";
import { ConceptView } from "./concept_view";
import { DiffView } from "./diff_view";
import { IndexView } from "./index_view";
import { PlanView } from "./plan_view";
import { TerminalView } from "./terminal_view";
import { UsageView } from "./token_view";

/** Every selectable area of the shell registry. */
export const PANEL_IDS = [
  "terminal",
  "web",
  "plan",
  "diff",
  "concepts",
  "tokens",
  "index",
  "document",
] as const;

export type PanelId = (typeof PANEL_IDS)[number];

/** The work panels; settings and composer are not part of this registry. */
export const WORKSPACE_PANELS = [
  "plan",
  "diff",
  "concepts",
  "tokens",
  "index",
  "web",
  "document",
] as const;

export type WorkspacePanelId = (typeof WORKSPACE_PANELS)[number];

export const PANEL_LABELS: Readonly<Record<PanelId, string>> = {
  terminal: "Терминал",
  document: "Документ",
  plan: "План",
  diff: "Сравнение",
  concepts: "Концепции",
  tokens: "Токены",
  index: "Индекс",
  web: "Web",
};

/** Selector groups: what belongs to the session, and what to the whole project. */
const SESSION_PANELS: readonly PanelId[] = ["document", "terminal", "concepts", "plan", "web", "diff"];

export const PANEL_GROUPS: readonly { readonly label: string; readonly ids: readonly PanelId[] }[] = [
  { label: "Сессия", ids: SESSION_PANELS },
  { label: "Проект", ids: ["tokens", "index"] },
];

/**
 * The stable identity of one workspace.
 *
 * A project may contain a session id that collides with a session in another
 * project, so both fields always travel together. Drafts and panel state are
 * keyed by this pair, never by the session id alone.
 */
export interface WorkspaceKey {
  readonly projectId: string;
  readonly sessionId: string;
}

/** The minimal terminal surface the shell swaps when its subscription changes. */
export interface ShellTerminal {
  write(data: string | Uint8Array): void;
  handleOutput?(frame: ArrayBuffer, activePtyId: string): boolean;
  dispose?(): void;
}

/**
 * A mounted work panel. The shell only owns its lifecycle: when the workspace
 * changes it calls an optional `dispose` and drops the instance.
 */
export type ShellPanel = object;

export type TerminalFactory = (
  host: HTMLElement,
  workspace: WorkspaceKey,
) => ShellTerminal;

export type ShellPanelFactory = (
  host: HTMLElement,
  workspace: WorkspaceKey,
) => ShellPanel;

export interface ShellViewOptions {
  /** The owner of server rows and drafts. W04 is used when omitted. */
  readonly store?: SessionStore;
  /** Terminal factory for the current PTY subscription. */
  readonly createTerminal?: TerminalFactory;
  /** Panel factories; a missing entry uses the real panel view. */
  readonly panels?: Partial<Record<WorkspacePanelId, ShellPanelFactory>> & {
    readonly terminal?: TerminalFactory;
  };
  /** Where the panel selector lives; the shell itself when omitted. */
  readonly navHost?: HTMLElement;
  /** Persistent project tools can live outside the active session row. */
  readonly toolsHost?: HTMLElement;
  readonly documentation?: (workspace: WorkspaceKey) => boolean;
  /** A session that AConsole itself works in: its Web dialog stands where others have a terminal. */
  readonly isWeb?: (workspace: WorkspaceKey) => boolean;
  readonly onPanelChange?: (panel: PanelId) => void;
  readonly onWorkspaceChange?: (workspace: WorkspaceKey) => void;
}

interface PanelEntry {
  readonly id: PanelId;
  readonly button: HTMLButtonElement;
  readonly host: HTMLElement;
  view: ShellPanel | null;
}

interface ShellStructure {
  readonly shell: HTMLElement;
  readonly nav: HTMLElement;
  readonly panels: HTMLElement;
  readonly settings: HTMLElement;
  readonly composer: HTMLElement;
}

const DEFAULT_PANEL_FACTORIES: Readonly<
  Record<WorkspacePanelId, ShellPanelFactory>
> = {
  document: (host, scope) => new DocumentPanel(host, scope),
  plan: (host) => new PlanView(host),
  diff: (host) => new DiffView(host),
  concepts: (host) => new ConceptView(host),
  tokens: (host) => new UsageView(host),
  index: (host) => new IndexView(host),
  web: (host) => host,
};

const createDefaultTerminal: TerminalFactory = (host) => new TerminalView(host);

const PANEL_ID_SET: ReadonlySet<string> = new Set(PANEL_IDS);

/** Runtime guard for values crossing the shell boundary. */
export function isPanelId(value: unknown): value is PanelId {
  return typeof value === "string" && PANEL_ID_SET.has(value);
}

/**
 * Apply the explicit selector rule.
 *
 * Selecting the already active work panel returns to the terminal. Selecting
 * the terminal again remains on the terminal; there is no second terminal.
 * In a Web session the dialog takes the place of the terminal.
 */
export function resolvePanelSelection(
  active: PanelId,
  requested: PanelId,
  home: PanelId = "terminal",
): PanelId {
  return active === requested ? home : requested;
}

/** Build and validate a stable workspace key. */
export function workspaceKey(
  projectId: string,
  sessionId: string,
): WorkspaceKey {
  return normalizeWorkspace({ projectId, sessionId });
}

/** Compare two workspace keys by both stable components. */
export function sameWorkspace(
  left: WorkspaceKey | null,
  right: WorkspaceKey | null,
): boolean {
  if (left === null || right === null) {
    return left === right;
  }
  return (
    left.projectId === right.projectId &&
    left.sessionId === right.sessionId
  );
}

/**
 * Shell panel selector.
 *
 * The shell keeps exactly one terminal for the current project/session
 * subscription. Work panels are created lazily, reused while their workspace
 * stays selected, and dropped when the subscription changes. The work
 * panels share the selector with the terminal; settings and composer remain
 * separate shell areas and are never dispatched through this registry.
 */
export class ShellView {
  private readonly root: HTMLElement;

  private readonly options: ShellViewOptions;

  private readonly storeValue: SessionStore;

  private readonly entries = new Map<PanelId, PanelEntry>();
  private readonly releaseThumbs: (() => void)[] = [];

  private structureValue: ShellStructure | null = null;

  private workspaceValue: WorkspaceKey | null = null;

  private activePanelValue: PanelId = "terminal";
  private documentation = false;

  private terminalValue: ShellTerminal | null = null;

  private terminalWorkspaceValue: WorkspaceKey | null = null;

  private terminalGenerationValue = 0;

  constructor(root: HTMLElement, options: ShellViewOptions = {}) {
    if (root === null || typeof root !== "object") {
      throw new TypeError("root must be an HTMLElement");
    }
    this.root = root;
    this.options = options;
    this.storeValue = options.store ?? new SessionStore();
  }

  get store(): SessionStore {
    return this.storeValue;
  }

  get activePanel(): PanelId {
    return this.activePanelValue;
  }

  get panel(): PanelId {
    return this.activePanelValue;
  }

  get activeWorkspace(): WorkspaceKey | null {
    return this.workspaceValue === null
      ? null
      : copyWorkspace(this.workspaceValue);
  }

  get workspace(): WorkspaceKey | null {
    return this.activeWorkspace;
  }

  /** The live terminal for the current workspace subscription. */
  get terminal(): ShellTerminal | null {
    return this.terminalValue;
  }

  get terminalWorkspace(): WorkspaceKey | null {
    return this.terminalWorkspaceValue === null
      ? null
      : copyWorkspace(this.terminalWorkspaceValue);
  }

  /** Increments only when a new project/session subscription is opened. */
  get terminalGeneration(): number {
    return this.terminalGenerationValue;
  }

  /** Settings stay in their own shell area, outside the panel registry. */
  get settingsArea(): HTMLElement | null {
    return this.structureValue?.settings ?? null;
  }

  /** Composer stays in its own shell area, outside the panel registry. */
  get composerArea(): HTMLElement | null {
    return this.structureValue?.composer ?? null;
  }

  get panelIds(): readonly PanelId[] {
    return PANEL_IDS;
  }

  get panelElements(): readonly HTMLElement[] {
    return Array.from(this.entries.values(), (entry) => entry.host);
  }

  /** Host element of one panel, or null for a foreign id. */
  panelElement(id: PanelId): HTMLElement | null {
    return this.entries.get(id)?.host ?? null;
  }

  /**
   * Select one panel.
   *
   * Repeating the active work panel returns to the terminal, as required by
   * the selector contract. A different panel replaces the previous one in
   * O(1); no terminal is created or re-bound by a panel switch.
   */
  openUsage(slice: UsageSlice): void {
    this.requireWorkspace("openUsage");
    this.showPanel("tokens");
    const view = this.entries.get("tokens")?.view;
    if (view instanceof UsagePanel) view.openSlice(slice);
  }

  selectPanel(requested: PanelId): void {
    if (!isPanelId(requested)) {
      throw new TypeError(`unknown panel: ${String(requested)}`);
    }
    this.requireWorkspace("selectPanel");
    this.showPanel(
      resolvePanelSelection(this.activePanelValue, requested, this.home()),
    );
  }

  /**
   * Show one workspace and bind the terminal to its subscription.
   *
   * Calling this with the same key is idempotent: the terminal and the active
   * panel are kept. A different key drops the previous work panels, opens one
   * new workspace and restores its requested panel or its default.
   */
  showWorkspace(key: WorkspaceKey, initial?: PanelId): void {
    const requested = normalizeWorkspace(key);
    const changed =
      this.workspaceValue === null ||
      !sameWorkspace(this.workspaceValue, requested);

    this.ensureStructure();
    this.workspaceValue = requested;
    this.storeValue.selectSession(requested.projectId, requested.sessionId);

    if (changed) this.resetWorkspaceViews();
    const docs = this.options.documentation?.(requested) === true;
    if (changed || docs !== this.documentation) {
      this.documentation = docs;
      this.arrangeTabs(this.options.isWeb?.(requested) === true);
      const start = initial && this.entries.get(initial)?.button.hidden === false ? initial : this.home();
      this.showPanel(start);
      if (changed) this.options.onWorkspaceChange?.(copyWorkspace(requested));
    } else {
      this.showPanel(this.activePanelValue);
    }
    for (const entry of this.entries.values()) {
      entry.button.disabled = false;
    }
  }

  get draft(): string {
    return this.getDraft();
  }

  set draft(value: string) {
    this.setDraft(value);
  }

  /** Draft of the active workspace, or of an explicitly named one. */
  getDraft(workspace: WorkspaceKey | null = this.workspaceValue): string {
    if (workspace === null) {
      return "";
    }
    const key = normalizeWorkspace(workspace);
    return this.storeValue.getDraft(key.projectId, key.sessionId);
  }

  /** Store a draft under the stable project/session key. */
  setDraft(
    text: string,
    workspace: WorkspaceKey | null = this.workspaceValue,
  ): void {
    if (typeof text !== "string") {
      throw new TypeError("draft text must be a string");
    }
    if (workspace === null) {
      throw new Error("setDraft requires showWorkspace(...)");
    }
    const key = normalizeWorkspace(workspace);
    this.storeValue.setDraft(key.projectId, key.sessionId, text);
  }

  clearDraft(workspace: WorkspaceKey | null = this.workspaceValue): void {
    if (workspace === null) {
      return;
    }
    const key = normalizeWorkspace(workspace);
    this.storeValue.clearDraft(key.projectId, key.sessionId);
  }

  /** Drop panel views, the terminal, and the DOM owned by this shell. */
  dispose(): void {
    for (const entry of this.entries.values()) {
      disposePanel(entry.view);
      entry.view = null;
    }
    this.disposeTerminal();
    this.entries.clear();
    for (const release of this.releaseThumbs.splice(0)) release();
    this.structureValue?.nav.remove();
    this.options.toolsHost?.replaceChildren();
    this.structureValue = null;
    this.documentation = false;
    this.workspaceValue = null;
    this.activePanelValue = "terminal";
    this.root.replaceChildren();
  }

  /**
   * Legacy text mount used by the current entrypoint until B08 wires the
   * application shell. It clears any live panel tree without touching drafts.
   */
  mount(text: string): void {
    this.dispose();
    const block = this.createElement("pre");
    block.textContent = text;
    this.root.append(block);
  }

  /** The panel a workspace opens with and comes back to. */
  private home(): PanelId {
    const workspace = this.workspaceValue;
    if (this.documentation) return "document";
    return workspace && this.options.isWeb?.(workspace) ? "web" : "terminal";
  }

  /** Keep keyboard and visual order together as the home panel changes. */
  private arrangeTabs(web: boolean): void {
    const first = this.home();
    const order: PanelId[] = [first, "concepts", "plan"];
    if (this.documentation && !web) order.push("terminal");
    if (first !== "web") order.push("web");
    order.push("diff");
    for (const id of SESSION_PANELS) {
      const tab = this.entries.get(id)?.button;
      if (!tab) continue;
      tab.hidden = !order.includes(id);
      if (id === "web") this.labelTab(tab, id, web ? "Диалог" : PANEL_LABELS.web);
    }
    for (const [at, id] of order.entries()) {
      const tab = this.entries.get(id)?.button;
      if (!tab) continue;
      tab.dataset.row = at >= 3 && order.length < 6 ? "secondary" : "primary";
      tab.parentElement?.append(tab);
    }
  }

  private labelTab(button: HTMLButtonElement, id: PanelId, label: string): void {
    button.textContent = label;
    button.title = label;
    const doc = this.ownerDocument();
    if (typeof doc.createElementNS === "function") button.prepend(icon(doc, id));
  }

  private showPanel(panel: PanelId): void {
    const structure = this.ensureStructure();
    const workspace = this.requireWorkspace("showPanel");
    const entry = this.entries.get(panel);
    if (entry === undefined) {
      throw new Error(`unknown panel: ${panel}`);
    }

    for (const candidate of this.entries.values()) {
      const active = candidate.id === panel;
      candidate.host.hidden = !active;
      candidate.host.dataset.active = active ? "true" : "false";
      candidate.button.dataset.active = active ? "true" : "false";
      setAriaPressed(candidate.button, active);
    }
    structure.shell.dataset.panel = panel;

    if (panel === "terminal") {
      this.ensureTerminal(workspace);
    } else {
      const kept = entry.view;
      this.ensurePanel(entry, workspace);
      // A panel that comes back on screen may show what has changed since.
      if (kept !== null && kept === entry.view && this.activePanelValue !== panel) {
        (kept as { shown?: () => void }).shown?.();
      }
    }

    const changed = this.activePanelValue !== panel;
    this.activePanelValue = panel;
    if (changed) {
      this.options.onPanelChange?.(panel);
    }
  }

  private ensureStructure(): ShellStructure {
    if (this.structureValue !== null) {
      return this.structureValue;
    }

    const shell = this.createElement("div");
    shell.className = "shell";
    shell.dataset.view = "shell";

    const nav = this.createElement("nav");
    nav.className = "shell-nav";
    nav.setAttribute("aria-label", "Разделы");
    nav.dataset.role = "panel-selector";

    const panels = this.createElement("main");
    panels.className = "shell-panels";

    const settings = this.createElement("section");
    settings.className = "shell-settings";
    settings.dataset.area = "settings";

    const composer = this.createElement("section");
    composer.className = "shell-composer";
    composer.dataset.area = "composer";

    const groups = new Map<PanelId, HTMLElement>();
    for (const group of PANEL_GROUPS) {
      const box = this.createElement("div");
      box.className = "shell-nav-group";
      box.setAttribute("role", "group");
      box.setAttribute("aria-label", group.label);
      const label = this.createElement("span");
      label.className = "shell-nav-label";
      label.textContent = group.label;
      box.append(label);
      const tools = group.ids.includes("tokens") && this.options.toolsHost;
      if (tools) tools.append(box);
      else nav.append(box);
      // The selected section stands on a glass thumb that moves between the buttons.
      this.releaseThumbs.push(attachSegmentThumb(box));
      for (const id of group.ids) groups.set(id, box);
    }

    for (const id of PANEL_IDS) {
      const host = this.createElement("section");
      host.className = "shell-panel";
      host.dataset.panel = id;
      host.dataset.active = "false";
      host.hidden = true;
      panels.append(host);

      const button = this.createElement("button");
      button.className = "shell-tab";
      button.dataset.panel = id;
      this.labelTab(button, id, PANEL_LABELS[id]);
      button.disabled = true;
      button.addEventListener("click", () => {
        if (this.workspaceValue !== null) {
          this.selectPanel(id);
        }
      });
      (groups.get(id) ?? nav).append(button);

      this.entries.set(id, { id, button, host, view: null });
    }

    if (this.options.navHost === undefined) {
      shell.append(nav);
    } else {
      this.options.navHost.append(nav);
    }
    shell.append(panels, settings, composer);
    this.root.append(shell);
    this.structureValue = { shell, nav, panels, settings, composer };
    return this.structureValue;
  }

  private ensurePanel(entry: PanelEntry, workspace: WorkspaceKey): void {
    if (entry.view !== null) {
      return;
    }
    const id = entry.id as WorkspacePanelId;
    const factory =
      this.options.panels?.[id] ?? DEFAULT_PANEL_FACTORIES[id];
    entry.host.replaceChildren();
    entry.view = factory(entry.host, copyWorkspace(workspace));
  }

  private ensureTerminal(workspace: WorkspaceKey): void {
    if (
      this.terminalValue !== null &&
      sameWorkspace(this.terminalWorkspaceValue, workspace)
    ) {
      return;
    }
    this.disposeTerminal();

    const entry = this.entries.get("terminal");
    if (entry === undefined) {
      throw new Error("terminal panel is not registered");
    }
    const factory =
      this.options.panels?.terminal ??
      this.options.createTerminal ??
      createDefaultTerminal;
    entry.host.replaceChildren();
    this.terminalValue = factory(entry.host, copyWorkspace(workspace));
    this.terminalWorkspaceValue = copyWorkspace(workspace);
    this.terminalGenerationValue += 1;
    entry.host.hidden = false;
    entry.host.dataset.active = "true";
  }

  private disposeTerminal(): void {
    this.terminalValue?.dispose?.();
    this.terminalValue = null;
    this.terminalWorkspaceValue = null;
    const entry = this.entries.get("terminal");
    if (entry !== undefined) {
      entry.host.replaceChildren();
      entry.host.hidden = true;
      entry.host.dataset.active = "false";
    }
  }

  private resetWorkspaceViews(): void {
    for (const entry of this.entries.values()) {
      if (entry.id === "terminal") {
        continue;
      }
      disposePanel(entry.view);
      entry.view = null;
      entry.host.replaceChildren();
      entry.host.hidden = true;
      entry.host.dataset.active = "false";
      entry.button.dataset.active = "false";
      setAriaPressed(entry.button, false);
    }
    this.disposeTerminal();
  }

  private requireWorkspace(operation: string): WorkspaceKey {
    if (this.workspaceValue === null) {
      throw new Error(`${operation} requires showWorkspace(...)`);
    }
    return this.workspaceValue;
  }

  private createElement<K extends keyof HTMLElementTagNameMap>(
    tag: K,
  ): HTMLElementTagNameMap[K] {
    return this.ownerDocument().createElement(tag);
  }

  private ownerDocument(): Document {
    const owner = this.root.ownerDocument;
    if (owner !== null) {
      return owner;
    }
    if (typeof document !== "undefined") {
      return document;
    }
    throw new Error("ShellView requires a DOM document");
  }
}

function normalizeWorkspace(key: WorkspaceKey): WorkspaceKey {
  if (key === null || typeof key !== "object") {
    throw new TypeError("workspace key must be an object");
  }
  const projectId = key.projectId;
  const sessionId = key.sessionId;
  if (typeof projectId !== "string" || projectId.length === 0) {
    throw new TypeError("projectId must be a non-empty string");
  }
  if (typeof sessionId !== "string" || sessionId.length === 0) {
    throw new TypeError("sessionId must be a non-empty string");
  }
  return Object.freeze({ projectId, sessionId });
}

function copyWorkspace(key: WorkspaceKey): WorkspaceKey {
  return { projectId: key.projectId, sessionId: key.sessionId };
}

function setAriaPressed(button: HTMLElement, pressed: boolean): void {
  if (typeof button.setAttribute === "function") {
    button.setAttribute("aria-pressed", pressed ? "true" : "false");
  }
}

function disposePanel(panel: ShellPanel | null): void {
  if (panel === null) {
    return;
  }
  const disposable = panel as { dispose?: () => void };
  if (typeof disposable.dispose === "function") {
    disposable.dispose();
  }
}
