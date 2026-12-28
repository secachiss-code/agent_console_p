import { describe, expect, it } from "vitest";

import { SessionStore } from "../../src/store/session_store";
import {
  PANEL_IDS,
  PANEL_LABELS,
  ShellView,
  WORKSPACE_PANELS,
  isPanelId,
  resolvePanelSelection,
  sameWorkspace,
  workspaceKey,
  type PanelId,
  type ShellPanelFactory,
  type ShellTerminal,
  type WorkspaceKey,
  type WorkspacePanelId,
} from "../../src/views/shell_view";

const PROJECT_A = "prj_a";
const PROJECT_B = "prj_b";
const SESSION_S = "s";
const SESSION_T = "t";

type Listener = (event: Event) => void;

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  hidden = false;

  disabled = false;

  private ownText = "";

  private readonly listeners = new Map<string, Listener[]>();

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

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = String(value);
  }

  click(): void {
    for (const listener of this.listeners.get("click") ?? []) {
      listener({ type: "click" } as Event);
    }
  }
}

class FakeDocument {
  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }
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

function shellTab(root: FakeElement, id: PanelId): FakeElement {
  const found = descendants(root).find(
    (node) => node.tagName === "BUTTON" && node.dataset.panel === id,
  );
  if (found === undefined) {
    throw new Error(`missing shell tab ${id}`);
  }
  return found;
}

function seededStore(): SessionStore {
  const store = new SessionStore();
  const first = store.applySnapshot({
    epoch: "epoch-a",
    snapshot: {
      seq: 1,
      nodes: [],
      sessions: [
        {
          session_id: SESSION_S,
          project_id: PROJECT_A,
          title: "A/s",
          status: "active",
        },
        {
          session_id: SESSION_T,
          project_id: PROJECT_A,
          title: "A/t",
          status: "active",
        },
      ],
    },
  });
  if (!first.accepted) {
    throw new Error(`fixture A rejected: ${first.status}`);
  }
  const second = store.applySnapshot({
    epoch: "epoch-b",
    snapshot: {
      seq: 1,
      nodes: [],
      sessions: [
        {
          session_id: SESSION_S,
          project_id: PROJECT_B,
          title: "B/s",
          status: "active",
        },
      ],
    },
  });
  if (!second.accepted) {
    throw new Error(`fixture B rejected: ${second.status}`);
  }
  return store;
}

class FakeTerminal implements ShellTerminal {
  readonly writes: Array<string | Uint8Array> = [];

  disposed = false;

  constructor(
    readonly host: HTMLElement,
    readonly workspace: WorkspaceKey,
  ) {
    (host as unknown as FakeElement).append(
      (host as unknown as FakeElement).ownerDocument.createElement("div"),
    );
  }

  write(data: string | Uint8Array): void {
    this.writes.push(data);
  }

  dispose(): void {
    this.disposed = true;
  }
}

class FakePanel {
  disposed = false;

  constructor(
    readonly id: WorkspacePanelId,
    readonly workspace: WorkspaceKey,
    readonly host: HTMLElement,
  ) {
    const element = host as unknown as FakeElement;
    const marker = element.ownerDocument.createElement("div");
    marker.dataset.panelView = id;
    element.append(marker);
  }

  dispose(): void {
    this.disposed = true;
  }
}

interface Harness {
  readonly root: FakeElement;
  readonly shell: ShellView;
  readonly terminals: FakeTerminal[];
  readonly panelCalls: Record<WorkspacePanelId, FakePanel[]>;
  readonly panelChanges: PanelId[];
  readonly workspaceChanges: WorkspaceKey[];
}

function setup(): Harness {
  const document = new FakeDocument();
  const root = document.createElement("div");
  const terminals: FakeTerminal[] = [];
  const panelCalls = {
    plan: [],
    diff: [],
    concepts: [],
    tokens: [],
    index: [],
    web: [],
    document: [],
  } as unknown as Record<WorkspacePanelId, FakePanel[]>;
  const panels = {} as Record<WorkspacePanelId, ShellPanelFactory>;
  for (const id of WORKSPACE_PANELS) {
    panels[id] = (host, workspace) => {
      const panel = new FakePanel(id, workspace, host);
      panelCalls[id].push(panel);
      return panel;
    };
  }

  const panelChanges: PanelId[] = [];
  const workspaceChanges: WorkspaceKey[] = [];
  const shell = new ShellView(asRoot(root), {
    store: seededStore(),
    createTerminal: (host, workspace) => {
      const terminal = new FakeTerminal(host, workspace);
      terminals.push(terminal);
      return terminal;
    },
    panels,
    onPanelChange: (panel) => panelChanges.push(panel),
    onWorkspaceChange: (workspace) => workspaceChanges.push(workspace),
  });
  return { root, shell, terminals, panelCalls, panelChanges, workspaceChanges };
}

describe("W18 panel selector", () => {
  it("dispatches all work panels and returns to the terminal on a repeated choice", () => {
    const { root, shell, terminals, panelCalls } = setup();
    const key = workspaceKey(PROJECT_A, SESSION_S);

    shell.showWorkspace(key);

    expect(shell.activePanel).toBe("terminal");
    expect(shell.workspace).toEqual(key);
    expect(shell.terminalWorkspace).toEqual(key);
    expect(shell.store.activeProjectId).toBe(PROJECT_A);
    expect(shell.store.activeSessionId).toBe(SESSION_S);
    expect(terminals).toHaveLength(1);
    expect(shell.terminal).toBe(terminals[0]);
    expect(terminals[0]?.workspace).toEqual(key);
    expect(shell.terminalGeneration).toBe(1);

    for (const id of WORKSPACE_PANELS) {
      shell.selectPanel(id);

      expect(shell.activePanel).toBe(id);
      expect(panelCalls[id]).toHaveLength(1);
      expect(panelCalls[id][0]?.id).toBe(id);
      expect(panelCalls[id][0]?.workspace).toEqual(key);
      expect(shell.terminal).toBe(terminals[0]);
      expect(shell.terminalGeneration).toBe(1);
      expect(shellTab(root, id).dataset.active).toBe("true");
      expect(shellTab(root, "terminal").dataset.active).toBe("false");

      const panel = panelCalls[id][0];
      shell.selectPanel(id);

      expect(shell.activePanel).toBe("terminal");
      expect(panelCalls[id]).toHaveLength(1);
      expect(panelCalls[id][0]).toBe(panel);
      expect(panel?.disposed).toBe(false);
      expect(shell.terminal).toBe(terminals[0]);
      expect(shell.terminalGeneration).toBe(1);
      expect(shellTab(root, id).dataset.active).toBe("false");
      expect(shellTab(root, "terminal").dataset.active).toBe("true");
    }

    expect(terminals).toHaveLength(1);
    expect(shell.terminalGeneration).toBe(1);
  });

  it("rebuilds the terminal only when the project/session subscription changes", () => {
    const { shell, terminals, panelCalls } = setup();
    const firstKey = workspaceKey(PROJECT_A, SESSION_S);

    shell.showWorkspace(firstKey);
    const firstTerminal = terminals[0]!;
    shell.selectPanel("plan");
    const firstPanel = panelCalls.plan[0]!;

    expect(shell.activePanel).toBe("plan");

    shell.showWorkspace(firstKey);
    expect(shell.activePanel).toBe("plan");
    expect(shell.terminal).toBe(firstTerminal);
    expect(shell.terminalGeneration).toBe(1);
    expect(firstTerminal.disposed).toBe(false);

    const secondKey = workspaceKey(PROJECT_A, SESSION_T);
    shell.showWorkspace(secondKey);

    expect(shell.activePanel).toBe("terminal");
    expect(shell.terminalGeneration).toBe(2);
    expect(terminals).toHaveLength(2);
    expect(terminals[1]).not.toBe(firstTerminal);
    expect(firstTerminal.disposed).toBe(true);
    expect(firstPanel.disposed).toBe(true);
    expect(shell.terminalWorkspace).toEqual(secondKey);
    expect(shell.store.activeSessionId).toBe(SESSION_T);

    shell.selectPanel("plan");
    expect(panelCalls.plan).toHaveLength(2);
    expect(panelCalls.plan[1]?.workspace).toEqual(secondKey);
    expect(panelCalls.plan[1]).not.toBe(firstPanel);

    const thirdKey = workspaceKey(PROJECT_B, SESSION_S);
    shell.showWorkspace(thirdKey);

    expect(shell.activePanel).toBe("terminal");
    expect(shell.terminalGeneration).toBe(3);
    expect(shell.terminalWorkspace).toEqual(thirdKey);
    expect(shell.workspace).toEqual(thirdKey);
    expect(shell.store.activeProjectId).toBe(PROJECT_B);
    expect(shell.store.activeSessionId).toBe(SESSION_S);
    expect(terminals[2]?.workspace).toEqual(thirdKey);
  });

  it("keeps drafts separate for colliding session ids and restores them by key", () => {
    const { shell } = setup();
    const firstA = workspaceKey(PROJECT_A, SESSION_S);
    const secondA = workspaceKey(PROJECT_A, SESSION_T);
    const firstB = workspaceKey(PROJECT_B, SESSION_S);

    shell.showWorkspace(firstA);
    expect(shell.draft).toBe("");
    shell.setDraft("draft A");

    shell.showWorkspace(secondA);
    expect(shell.draft).toBe("");
    shell.setDraft("draft T");

    shell.showWorkspace(firstB);
    expect(shell.draft).toBe("");
    shell.setDraft("draft B");

    expect(shell.getDraft(firstA)).toBe("draft A");
    expect(shell.getDraft(secondA)).toBe("draft T");
    expect(shell.getDraft(firstB)).toBe("draft B");
    expect(shell.store.getDraft(PROJECT_A, SESSION_S)).toBe("draft A");
    expect(shell.store.getDraft(PROJECT_A, SESSION_T)).toBe("draft T");
    expect(shell.store.getDraft(PROJECT_B, SESSION_S)).toBe("draft B");

    shell.showWorkspace(firstA);
    expect(shell.draft).toBe("draft A");
    shell.draft = "draft A edited";

    shell.showWorkspace(firstB);
    expect(shell.draft).toBe("draft B");
    expect(shell.store.getDraft(PROJECT_A, SESSION_S)).toBe("draft A edited");
    expect(shell.store.getDraft(PROJECT_B, SESSION_S)).toBe("draft B");

    shell.showWorkspace(secondA);
    expect(shell.draft).toBe("draft T");

    shell.showWorkspace(firstA);
    expect(shell.draft).toBe("draft A edited");
  });

  it("routes nav buttons through the same selector and toggles back to the terminal", () => {
    const { root, shell, terminals } = setup();
    shell.showWorkspace(workspaceKey(PROJECT_A, SESSION_S));

    expect(shellTab(root, "index").disabled).toBe(false);
    expect(shellTab(root, "index").attributes["aria-pressed"]).toBe("false");

    shellTab(root, "index").click();
    expect(shell.activePanel).toBe("index");
    expect(shellTab(root, "index").attributes["aria-pressed"]).toBe("true");

    shellTab(root, "index").click();
    expect(shell.activePanel).toBe("terminal");
    expect(shellTab(root, "index").attributes["aria-pressed"]).toBe("false");
    expect(shellTab(root, "terminal").attributes["aria-pressed"]).toBe("true");
    expect(terminals).toHaveLength(1);
  });

  it("refuses foreign panel ids and actions without a current subscription", () => {
    const { shell } = setup();

    expect(() => shell.selectPanel("plan")).toThrow(/showWorkspace/);
    expect(() =>
      shell.showWorkspace({ projectId: "", sessionId: SESSION_S }),
    ).toThrow(TypeError);
    expect(() =>
      shell.showWorkspace({ projectId: PROJECT_A, sessionId: "" }),
    ).toThrow(TypeError);

    shell.showWorkspace(workspaceKey(PROJECT_A, SESSION_S));
    shell.selectPanel("tokens");
    expect(shell.activePanel).toBe("tokens");

    const before = shell.activePanel;
    expect(() => shell.selectPanel("settings" as PanelId)).toThrow(TypeError);
    expect(() => shell.selectPanel("composer" as PanelId)).toThrow(TypeError);
    expect(() =>
      shell.selectPanel(undefined as unknown as PanelId),
    ).toThrow(TypeError);
    expect(shell.activePanel).toBe(before);

    shell.selectPanel("terminal");
    expect(shell.activePanel).toBe("terminal");
    shell.selectPanel("terminal");
    expect(shell.activePanel).toBe("terminal");

    expect(shell.panelElement("settings" as PanelId)).toBeNull();
    expect(shell.panelElement("composer" as PanelId)).toBeNull();
    expect(shell.settingsArea?.dataset.area).toBe("settings");
    expect(shell.composerArea?.dataset.area).toBe("composer");

    expect(PANEL_IDS).toEqual([
      "terminal",
      "web", "plan",
      "diff",
      "concepts",
      "tokens",
      "index",
      "document",
    ]);
    expect(WORKSPACE_PANELS).toEqual([
      "plan",
      "diff",
      "concepts",
      "tokens",
      "index",
      "web",
      "document",
    ]);
    expect(isPanelId("settings")).toBe(false);
    expect(isPanelId("composer")).toBe(false);
    expect(isPanelId("plan")).toBe(true);
  });

  it("implements the exact active-equals-requested selection rule", () => {
    for (const active of PANEL_IDS) {
      for (const requested of PANEL_IDS) {
        const expected =
          active === requested && requested !== "terminal"
            ? "terminal"
            : requested;
        expect(resolvePanelSelection(active, requested)).toBe(expected);
      }
    }

    expect(PANEL_LABELS.terminal).toBe("Терминал");
    expect(PANEL_LABELS.plan).toBe("План");
    expect(sameWorkspace(workspaceKey(PROJECT_A, "s"), workspaceKey(PROJECT_A, "s"))).toBe(true);
    expect(sameWorkspace(workspaceKey(PROJECT_A, "s"), workspaceKey(PROJECT_B, "s"))).toBe(false);
  });
});
