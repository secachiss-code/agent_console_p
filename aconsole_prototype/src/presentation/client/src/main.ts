import { MODE_NAMES, SessionWork, type WorkMode } from "./store/session_work";
import { attachSegmentThumb } from "./ui/glass";
import { icon as glyph } from "./ui/icons";
import { CreateSessionPresenter, isDeletedSession } from "./presenters/create_session_presenter";
import { CompanionLink, shareLimits } from "./store/companion_link";
import { WEB_PROFILE, WEB_TITLE, WebSessions, type WebActivity } from "./store/web_sessions";
import { ApprovalQueue, type ApprovalCoverage } from "./store/approval_queue";
import { DiagnosticsLink, type DiagnosticsFilter } from "./store/project_state_follower";
import { SessionStore, type SessionRecord } from "./store/session_store";
import { BuildWatch } from "./store/build_watch";
import { applyUiPrefs, uiPrefs, watchUiPrefs } from "./store/ui_prefs";
import {
  WsClient,
  type WsClientOptions,
  type WsClientState,
} from "./transport/ws_client";
import { markStopped, SessionTerminalView, type SessionPlaces } from "./views/session_terminal_view";
import { AgentLimitsSidebar, groupByAgent } from "./views/agent_limits_sidebar";
import { ApprovalPanel } from "./views/approval_panel";
import { SettingsMenu } from "./views/settings_menu";
import { liveWorkspacePanels } from "./views/live_workspace_panels";
import { isPanelId, ShellView } from "./views/shell_view";
import { Workbench } from "./views/workbench";
import type { ProjectSlots } from "./views/project_card";
import type { PageData } from "./transport/control_link";
import type { Place } from "./store/workbench_layout";
import { SessionMenu, type SessionActions } from "./views/session_menu";
import { FixSidebar } from "./views/fix_sidebar";
import { showAgentChoices, showSetupForm, type DetectedAgent } from "./views/workspace_setup_view";

/** A CLI process of a session; busy while the model is working on a turn. */
export interface RunningAgent {
  readonly profile: string;
  readonly busy: boolean;
}

/** What a session row needs to know besides its record. */
export interface SessionActivity {
  readonly running: ReadonlyMap<string, RunningAgent>;
  /** Requests of the session that wait for a person. */
  readonly waiting: (sessionId: string) => number;
  readonly coverage: (sessionId: string) => ApprovalCoverage | undefined;
  /** CLI profiles busy with finding fixes. */
  readonly frozen?: ReadonlySet<string>;
  /** The conversation of a Web session, once it has one. */
  readonly web?: (sessionId: string) => WebActivity | undefined;
}

const COVERAGE_TEXT: Readonly<Record<string, string>> = {
  active: "Разрешения под контролем AConsole",
  partial: "Разрешения контролируются частично",
  lost: "Нет связи с агентом, разрешения не контролируются",
  unavailable: "AConsole не контролирует разрешения этого агента",
  off: "Контроль разрешений выключен в настройках",
};

/** The visible state of the browser's connection to the E0 daemon. */
export type ClientConnectionState = "connecting" | "ready" | "error" | "disposed";

/**
 * The bootstrap document issued by E0.
 *
 * The local listener has no fixed route configuration, so both camelCase and
 * snake_case spellings are accepted. `endpoint`, `transport`, and `auth` may
 * wrap the URL and token, matching the shape returned by the Python runtime.
 */
export interface ClientBootstrap {
  readonly wsUrl?: string;
  readonly ws_url?: string;
  readonly websocketUrl?: string;
  readonly websocket_url?: string;
  readonly url?: string;
  readonly baseUrl?: string;
  readonly base_url?: string;
  readonly token?: string;
  readonly accessToken?: string;
  readonly access_token?: string;
  readonly projectId?: string;
  readonly profiles?: readonly string[];
  readonly agents?: readonly DetectedAgent[];
  readonly projectRoot?: string;
  readonly setup?: boolean;
  readonly project_id?: string;
  readonly project?: string | Readonly<Record<string, unknown>>;
  readonly endpoint?: string | Readonly<Record<string, unknown>>;
  readonly transport?: Readonly<Record<string, unknown>>;
  readonly auth?: Readonly<Record<string, unknown>>;
  readonly session?: Readonly<Record<string, unknown>>;
  readonly principal?: Readonly<Record<string, unknown>>;
  readonly autoReconnect?: boolean;
  readonly auto_reconnect?: boolean;
  readonly reconnectDelayMs?: number;
  readonly reconnect_delay_ms?: number;
  readonly requestTimeoutMs?: number;
  readonly request_timeout_ms?: number;
  readonly helloTimeoutMs?: number;
  readonly hello_timeout_ms?: number;
  /** Optional pre-created store; the entrypoint creates one when omitted. */
  readonly store?: SessionStore;
  /** The session and panel to show again, and where to report later choices. */
  readonly place?: Place | null;
  readonly onPlace?: (place: Place) => void;
  /** Hears how many permission requests wait for a person. */
  readonly onWaiting?: (count: number) => void;
  /** The open projects of the window, for the project choice in Settings. */
  readonly projects?: () => readonly { id: string; label: string }[];
  readonly [key: string]: unknown;
}

/** The handle returned once the first snapshot pass has settled. */
export interface ClientHandle {
  readonly application: ClientApplication;
  readonly root: HTMLElement;
  readonly store: SessionStore;
  readonly client: WsClient;
  readonly shell: ShellView;
  readonly state: ClientConnectionState;
  readonly connectionState: ClientConnectionState;
  readonly error: string | null;
  connectAndLoadSnapshot(): Promise<void>;
  reconnect(): Promise<void>;
  dispose(): void;
}

interface NormalizedBootstrap {
  readonly url: string;
  readonly projectId: string;
  readonly token: string | null;
  readonly autoReconnect: boolean;
  readonly reconnectDelayMs: number;
  readonly requestTimeoutMs: number | undefined;
  readonly helloTimeoutMs: number | undefined;
}

const CONNECTION_LABELS: Readonly<Record<ClientConnectionState, string>> = {
  connecting: "Подключение",
  ready: "Готово",
  error: "Ошибка",
  disposed: "Закрыто",
};

const DEFAULT_RECONNECT_DELAY_MS = 500;

/**
 * The browser application behind the B08 entrypoint.
 *
 * It owns one store, one transport, one shell, and one small connection view.
 * A snapshot is requested through W05 (`catchUp`), which also recovers the
 * current cursor after reconnect and ignores work from an older socket
 * generation. Rendering only reads confirmed store rows.
 */
export class ClientApplication {
  private readonly view: ClientView;
  private readonly work: SessionWork;

  private readonly storeValue: SessionStore;

  private readonly clientValue: WsClient;

  private readonly shellValue: ShellView;

  private readonly projectId: string;

  private readonly autoReconnect: boolean;

  private readonly reconnectDelayMs: number;

  private readonly unsubscribeStore: () => void;

  private readonly unsubscribeClient: () => void;

  private stateValue: ClientConnectionState = "connecting";

  private errorValue: string | null = null;

  private disposed = false;

  private everReady = false;

  private loadGeneration = 0;

  /** The saved choice; used once, after the first snapshot. */
  private place: Place | null;

  private readonly onPlace: (place: Place) => void;

  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  private readonly agentLimits: AgentLimitsSidebar | null;
  private readonly approvals: ApprovalQueue | null;
  private readonly approvalPanel: ApprovalPanel | null;
  private readonly settingsMenu: SettingsMenu | null;
  /** Opens the dialog that registers an agent profile; set once the view is ready. */
  private addProfile: (() => void) | null = null;
  private readonly companion: CompanionLink | null;
  private readonly webSessions: WebSessions | null;
  private readonly fixSidebar: FixSidebar | null;

  /** Session id → CLI running in this project, and whether its model is mid-turn. */
  private running: ReadonlyMap<string, RunningAgent> = new Map();
  /** CLI profiles busy with finding fixes; their sessions are frozen. */
  private frozen: ReadonlySet<string> = new Set();

  constructor(
    private readonly root: HTMLElement,
    bootstrap: ClientBootstrap,
  ) {
    const normalized = normalizeBootstrap(bootstrap);
    this.projectId = normalized.projectId;
    this.autoReconnect = normalized.autoReconnect;
    this.reconnectDelayMs = normalized.reconnectDelayMs;

    this.storeValue =
      bootstrap.store instanceof SessionStore
        ? bootstrap.store
        : new SessionStore();
    this.place = bootstrap.place ?? null;
    this.onPlace = bootstrap.onPlace ?? (() => {});
    this.work = new SessionWork(this.projectId);
    this.view = new ClientView(root, this.work, (mode) => this.switchMode(mode));
    const diagnostics = new DiagnosticsLink();
    const isWeb = (sessionId: string): boolean => this.storeValue.list(this.projectId)
      .some((row) => row.sessionId === sessionId && row.web === true);
    this.shellValue = new ShellView(this.view.shellHost, {
      store: this.storeValue,
      navHost: this.view.sessionNav,
      toolsHost: this.view.workspaceHost,
      documentation: ({ sessionId }) => this.work.mode(sessionId) === "docs",
      isWeb: (workspace) => isWeb(workspace.sessionId),
      onPanelChange: (panel) => {
        const id = this.shellValue.activeWorkspace?.sessionId;
        if (id) this.work.remember(id, panel);
        this.reportPlace();
      },
      onWorkspaceChange: () => { this.reportPlace(); },
      panels: bootstrap.setup === true ? liveWorkspacePanels(() => this.clientValue, diagnostics,
        (extension, back) => {
          void this.settingsMenu?.open("extensions",
            extension === undefined ? undefined : { extension, back: back ?? (() => {}) });
        }, () => this.companion,
        () => this.openPlan(), () => bootstrap.profiles ?? [], isWeb) : undefined,
      createTerminal: bootstrap.setup === true
        ? (host, workspace) => new SessionTerminalView(
            host, this.clientValue, workspace.sessionId, bootstrap.profiles ?? [],
            this.view.sessionPlaces,
            bootstrap.projectRoot ? (filter) => {
              diagnostics.open(filter);
              this.shellValue.selectPanel("index");
            } : undefined,
            (slice) => this.shellValue.openUsage(slice),
          )
        : undefined,
    });

    const clientOptions: WsClientOptions = {
      store: this.storeValue,
      requestTimeoutMs: normalized.requestTimeoutMs,
      helloTimeoutMs: normalized.helloTimeoutMs,
    };
    this.clientValue = new WsClient(normalized.url, clientOptions);
    this.agentLimits = bootstrap.setup === true && bootstrap.projectRoot
      ? new AgentLimitsSidebar(this.view.limitsHost, this.clientValue, (id) =>
          this.storeValue.list(this.projectId).find((session) => session.sessionId === id)?.title,
        (rows) => {
          shareLimits(groupByAgent(rows).map((row) => ({ profile: row.profile_id, status: row.status,
            windows: row.windows.map((w) => ({ label: w.label, used: w.used_percent, resetsAt: w.resets_at })),
            updatedAt: row.updated_at })));
          const next = new Map(rows.map((row) => [row.session_id,
            { profile: row.profile_id, busy: row.busy === true }]));
          const same = next.size === this.running.size &&
            [...next].every(([id, agent]) => {
              const was = this.running.get(id);
              return was?.profile === agent.profile && was.busy === agent.busy;
            });
          if (same) return;
          this.running = next;
          this.renderSessions();
        })
      : null;

    const live = bootstrap.setup === true && Boolean(bootstrap.projectRoot);
    this.companion = live ? new CompanionLink(this.clientValue, this.projectId) : null;
    this.webSessions = this.companion === null ? null
      : new WebSessions(this.clientValue, this.companion, () => { this.renderSessions(); });
    this.fixSidebar = live ? new FixSidebar(root.ownerDocument, this.clientValue, (batch) => {
      this.openDiagnostics(diagnostics, `batch:${batch}`);
    }, (profiles) => { this.freeze(profiles); }) : null;
    if (this.fixSidebar !== null) this.view.placeFixes(this.fixSidebar.element);
    this.approvals = live ? new ApprovalQueue(this.clientValue) : null;
    this.approvals?.subscribe(() => {
      this.renderSessions();
      bootstrap.onWaiting?.(this.approvals?.requests.length ?? 0);
    });
    this.approvalPanel = this.approvals !== null
      ? new ApprovalPanel(this.view.approvalHost, this.approvals, (id) =>
          `${projectNameOf(bootstrap.projectRoot ?? "")} · ${this.storeValue.list(this.projectId).find((session) => session.sessionId === id)?.title ?? id}`,
        (id) => { this.openWorkspace(this.projectId, id); })
      : null;
    this.settingsMenu = live ? new SettingsMenu(
      this.view.headActions, root, this.clientValue, projectNameOf(bootstrap.projectRoot ?? ""),
      () => this.shellValue.activeWorkspace?.sessionId
        ?? this.storeValue.list(this.projectId)[0]?.sessionId, this.projectId, {
        profiles: () => bootstrap.profiles ?? [],
        detected: () => bootstrap.agents ?? [],
        addProfile: () => { this.addProfile?.(); },
        limits: (host) => { this.agentLimits?.mountSettings(host); },
        projects: bootstrap.projects,
      }) : null;
    root.addEventListener("aconsole:settings", (event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : undefined;
      if (typeof detail === "string" || detail === undefined) {
        void this.settingsMenu?.open(detail);
        return;
      }
      const record = asRecord(detail);
      const section = typeof record?.["section"] === "string" ? record["section"] : undefined;
      const projects = Array.isArray(record?.["projects"])
        ? (record["projects"] as { id: string; label: string }[]) : undefined;
      void this.settingsMenu?.open(section, undefined, projects);
    });

    this.unsubscribeStore = this.storeValue.subscribe((): void => {
      this.renderSessions();
    });
    this.unsubscribeClient = this.clientValue.onState(
      (state: WsClientState): void => {
        this.handleTransportState(state);
      },
    );
    this.view.setSelectHandler((projectId, sessionId): void => {
      this.openWorkspace(projectId, sessionId);
    });
    this.view.setWaitingHandler((sessionId): void => {
      this.approvalPanel?.showSession(sessionId);
    });
    if (bootstrap.setup === true) {
      const rpc = (method: string, params: Record<string, unknown> = {}): Promise<unknown> =>
        (this.clientValue.request as (m: string, p: unknown) => Promise<unknown>)(method, params);
      this.view.setSessionActions({
        moveMode: (id) => {
          const mode = this.work.mode(id) === "code" ? "docs" : "code";
          this.work.assign(id, mode);
          if (this.shellValue.activeWorkspace?.sessionId === id) {
            this.work.remember(id, mode === "docs" ? "document" : "terminal");
            this.openWorkspace(this.projectId, id);
          } else this.renderSessions();
        },
        start: (sessionId, profile) => {
          this.openWorkspace(this.projectId, sessionId);
          if (this.shellValue.activeWorkspace?.sessionId !== sessionId) return;
          if (this.shellValue.activePanel !== "terminal") this.shellValue.selectPanel("terminal");
          const terminal = this.shellValue.terminal;
          if (terminal instanceof SessionTerminalView) terminal.startAgent(profile);
        },
        rename: async (sessionId, title) => { await rpc("session.rename", { session_id: sessionId, title }); },
        stop: async (sessionId) => {
          const status = await rpc("pty.status", { session_id: sessionId }) as { pty_id?: unknown };
          if (typeof status.pty_id === "string") {
            markStopped(status.pty_id);
            await rpc("pty.stop", { session_id: sessionId, pty_id: status.pty_id });
          }
          this.running = new Map([...this.running].filter(([id]) => id !== sessionId));
          this.renderSessions();
        },
        archive: async (sessionId) => {
          await rpc("session.archive", { session_id: sessionId });
          this.reopenIfActive(sessionId);
        },
        restore: async (sessionId) => {
          await rpc("session.restore", { session_id: sessionId });
          this.reopenIfActive(sessionId);
        },
        remove: async (sessionId) => {
          await rpc("session.delete", { session_id: sessionId });
          this.work.remove(sessionId);
          if (this.storeValue.activeSessionId === sessionId) this.closeWorkspace();
        },
      }, bootstrap.profiles ?? []);
    }
    if (Array.isArray(bootstrap.profiles)) {
      const presenter = new CreateSessionPresenter({
        rpc: { request: (method, params) => this.clientValue.request(method, params) },
        store: this.storeValue,
        selectSession: (projectId, sessionId) => {
          this.work.assign(sessionId, this.work.selected);
          this.openWorkspace(projectId, sessionId);
        },
      });
      this.view.setCreateHandler(
        bootstrap.profiles,
        async (title, profileId) => {
          const form = { projectId: this.projectId, title, profileId };
          const session = await presenter.submit(form);
          // The request id protects a retry of a lost reply. Once the outcome is
          // known, the same title and agent must start another session.
          if (session !== null || isDeletedSession(presenter.error)) {
            presenter.resetAttempt(form);
          }
          if (session === null) {
            throw new Error(messageOf(presenter.error ?? "Could not create session"));
          }
        },
        live,
      );
    }
    if (bootstrap.setup === true) {
      this.view.showProject(bootstrap.projectRoot ?? null);
      const saveProfile = async (name: string, executable: string) => {
        await this.clientValue.request("profile.register", { name, executable });
        window.location.reload();
      };
      const customProfile = () => showSetupForm(this.view.shellHost, {
        title: "Добавить профиль агента",
        instruction: "Укажите абсолютный путь к исполняемому файлу на этом компьютере.",
        fields: [
          { label: "Имя профиля" },
          { label: "Исполняемый файл агента", placeholder: "/usr/local/bin/agent" },
        ],
        button: "Сохранить профиль",
        submit: ([name = "", executable = ""]) => saveProfile(name, executable),
      });
      const existing = new Set(bootstrap.profiles ?? []);
      const showProfile = () => showAgentChoices(
        this.view.shellHost, bootstrap.agents ?? [], existing,
        (agent) => saveProfile(agent.name, agent.executable),
        customProfile,
      );
      this.view.setProfileHandler(showProfile);
      this.addProfile = showProfile;
      if ((bootstrap.profiles ?? []).length === 0) {
        showProfile();
      } else {
        this.view.showEmptyWorkspace();
      }
    }
    this.stateValue = "connecting";
    this.view.setConnection("connecting", null);
    this.renderSessions();
  }

  get rootElement(): HTMLElement {
    return this.root;
  }

  get store(): SessionStore {
    return this.storeValue;
  }

  get client(): WsClient {
    return this.clientValue;
  }

  get projectSlots(): ProjectSlots {
    return this.view.projectSlots;
  }

  get shell(): ShellView {
    return this.shellValue;
  }

  get state(): ClientConnectionState {
    return this.stateValue;
  }

  get connectionState(): ClientConnectionState {
    return this.stateValue;
  }

  get error(): string | null {
    return this.errorValue;
  }

  /** Load the first accepted snapshot for the bootstrap project. */
  async connectAndLoadSnapshot(): Promise<void> {
    await this.load(true);
  }

  /** Reconnect and let W05 restore the cursor or take a fresh snapshot. */
  async reconnect(): Promise<void> {
    if (this.disposed) {
      return;
    }
    this.cancelReconnect();
    await this.load(false);
  }

  /** Release every subscription, the shell, and the socket. */
  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.loadGeneration += 1;
    this.cancelReconnect();
    this.unsubscribeStore();
    this.unsubscribeClient();
    this.shellValue.dispose();
    this.agentLimits?.dispose();
    this.approvalPanel?.dispose();
    this.approvals?.dispose();
    this.settingsMenu?.dispose();
    this.webSessions?.dispose();
    this.companion?.dispose();
    this.fixSidebar?.dispose();
    this.clientValue.dispose();
    this.view.dispose();
    this.stateValue = "disposed";
    this.errorValue = null;
  }

  private async load(initial: boolean): Promise<void> {
    if (this.disposed) {
      return;
    }
    const generation = ++this.loadGeneration;
    this.errorValue = null;
    this.setConnection("connecting", null);
    try {
      if (this.storeValue.activeProjectId !== this.projectId) {
        this.storeValue.selectProject(this.projectId);
      }
      this.clientValue.connect();
      const cursor = initial ? null : this.storeValue.cursor(this.projectId);
      await this.clientValue.catchUp(this.projectId, cursor);
      if (this.isStale(generation)) {
        return;
      }
      this.everReady = true;
      this.setConnection("ready", null);
      this.companion?.hello();
      void this.webSessions?.refresh();
      this.restorePlace();
    } catch (error) {
      if (this.isStale(generation)) {
        return;
      }
      this.setConnection("error", messageOf(error));
    }
  }

  private restorePlace(): void {
    const place = this.place;
    this.place = null;
    if (place?.session == null || this.shellValue.activeWorkspace !== null ||
      !this.storeValue.list(this.projectId).some((row) => row.sessionId === place.session)) return;
    if (isPanelId(place.panel)) this.work.remember(place.session, place.panel);
    this.openWorkspace(this.projectId, place.session);
  }

  /** The Plan tab of the current session of this project; an open plan stays on screen. */
  private openPlan(): boolean {
    const shell = this.shellValue;
    if (shell.workspace === null) return false;
    if (shell.activePanel !== "plan") shell.selectPanel("plan");
    return true;
  }

  private reportPlace(): void {
    this.onPlace({
      session: this.shellValue.activeWorkspace?.sessionId ?? null, panel: this.shellValue.activePanel,
    });
  }

  private handleTransportState(state: WsClientState): void {
    if (this.disposed) {
      return;
    }
    if (state === "open") {
      if (this.stateValue !== "ready") {
        this.setConnection("connecting", null);
      }
      return;
    }
    if (state !== "closed" && state !== "error") {
      return;
    }
    if (!this.everReady) {
      return;
    }
    const message = state === "error" ? "Ошибка WebSocket" : "Связь потеряна";
    this.setConnection("error", message);
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (!this.autoReconnect || this.disposed || this.reconnectTimer !== null) {
      return;
    }
    this.reconnectTimer = setTimeout((): void => {
      this.reconnectTimer = null;
      if (!this.disposed) {
        void this.reconnect();
      }
    }, this.reconnectDelayMs);
  }

  private cancelReconnect(): void {
    if (this.reconnectTimer === null) {
      return;
    }
    clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
  }

  private isStale(generation: number): boolean {
    return this.disposed || generation !== this.loadGeneration;
  }

  private setConnection(
    state: ClientConnectionState,
    error: string | null,
  ): void {
    this.stateValue = state;
    this.errorValue = error;
    this.view.setConnection(state, error);
    this.renderSessions();
  }

  private renderSessions(): void {
    if (this.disposed) {
      return;
    }
    const scope = this.storeValue.activeProjectId ?? this.projectId;
    const rows = this.storeValue.list(scope);
    const active =
      scope === this.projectId ? this.storeValue.activeSessionId : null;
    this.view.renderSessions(rows, active, {
      running: this.running,
      waiting: (id) => this.approvals?.waiting(id) ?? 0,
      coverage: (id) => this.approvals?.coverage(id),
      frozen: this.frozen,
      web: (id) => this.webSessions?.of(id),
    });
    const terminal = this.shellValue.terminal;
    const open = this.shellValue.activeWorkspace?.sessionId;
    if (terminal instanceof SessionTerminalView) terminal.setFrozen(this.frozen);
    if (terminal instanceof SessionTerminalView && open !== undefined) {
      terminal.setActivity(this.running.get(open)?.busy === true, (this.approvals?.waiting(open) ?? 0) > 0);
    }
  }

  /** A finding fix took a CLI or let it go: freeze or thaw the sessions of that CLI. */
  private freeze(profiles: readonly string[]): void {
    const next = new Set(profiles);
    if (next.size === this.frozen.size && [...next].every((name) => this.frozen.has(name))) return;
    this.frozen = next;
    this.view.setFrozen(next);
    this.renderSessions();
  }

  /** Open Index → Diagnostics at ``filter``, in the open session or the newest live one. */
  private openDiagnostics(link: DiagnosticsLink, filter: DiagnosticsFilter): void {
    if (this.shellValue.activeWorkspace === null) {
      const first = this.storeValue.list(this.projectId).find((session) =>
        session.status !== "archived" && this.work.mode(session.sessionId) === this.work.selected);
      if (first === undefined) return;
      this.openWorkspace(this.projectId, first.sessionId);
    }
    link.open(filter);
    this.shellValue.selectPanel("index");
  }

  /** Re-bind the terminal after archive/restore so it shows the new state. */
  private reopenIfActive(sessionId: string): void {
    if (this.storeValue.activeSessionId !== sessionId) return;
    this.shellValue.dispose();
    this.openWorkspace(this.projectId, sessionId);
  }

  private switchMode(mode: WorkMode): void {
    if (mode === this.work.selected) return;
    this.work.selected = mode;
    const candidates = this.storeValue.list(this.projectId).filter((row) =>
      row.status !== "archived" && this.work.mode(row.sessionId) === mode);
    const previous = this.work.previous();
    const last = candidates.find((row) => row.sessionId === previous) ?? candidates[0];
    if (last) this.openWorkspace(this.projectId, last.sessionId);
    else this.closeWorkspace();
  }

  private closeWorkspace(): void {
    this.shellValue.dispose();
    this.reportPlace();
    this.storeValue.clearActiveSession();
    this.view.showEmptyWorkspace();
    this.renderSessions();
  }

  private openWorkspace(projectId: string, sessionId: string): void {
    if (this.disposed) {
      return;
    }
    try {
      this.view.shellHost.querySelector(".workspace-setup")?.remove();
      this.view.shellHost.querySelector(".workspace-empty")?.remove();
      const changed = this.shellValue.activeWorkspace?.sessionId !== sessionId;
      this.work.enter(sessionId);
      const panel = this.work.panel(sessionId);
      this.shellValue.showWorkspace({ projectId, sessionId }, isPanelId(panel) ? panel : undefined);
      if (changed) this.view.sessionNav.parentElement?.scrollIntoView?.({ block: "nearest" });
    } catch (error) {
      this.setConnection("error", messageOf(error));
    }
  }
}

/**
 * Mount the client on an existing element and finish the first snapshot pass.
 *
 * Connection failures are rendered in the returned handle instead of
 * rejecting, so an empty store still presents the confirmed error state.
 */
export async function startClient(
  root: HTMLElement,
  bootstrap: ClientBootstrap,
): Promise<ClientHandle> {
  const application = new ClientApplication(root, bootstrap);
  await application.connectAndLoadSnapshot();
  return createHandle(application);
}

/** Legacy entrypoint kept for callers that only need the shell text mount. */
export function boot(
  root: HTMLElement,
  bootstrap: ClientBootstrap | null = windowBootstrap(),
): void {
  if (bootstrap === null) {
    const shell = new ShellView(root);
    shell.mount("aconsole");
    return;
  }
  void startClient(root, bootstrap).catch((error: unknown): void => {
    root.textContent = `AConsole could not start: ${messageOf(error)}`;
  });
}

class ClientView {
  readonly limitsHost: HTMLElement;

  readonly headActions: HTMLElement;
  private readonly status: HTMLElement;

  private readonly detail: HTMLElement;

  private readonly list: HTMLElement;

  readonly shellHost: HTMLElement;

  /** The row under the workspace where a permission request appears. */
  readonly approvalHost: HTMLElement;

  private waitingHandler: ((sessionId: string) => void) | null = null;

  readonly sessionNav: HTMLElement;
  private readonly modeButtons = new Map<WorkMode, HTMLButtonElement>();
  private readonly stopModeThumb: () => void;

  readonly workspaceHost: HTMLElement;

  private readonly archivedList: HTMLElement;

  private readonly archivedBox: HTMLDetailsElement;

  private readonly archivedCount: HTMLElement;

  private readonly container: HTMLElement;

  private readonly stopPrefs: () => void;

  private readonly projectSwitch: HTMLButtonElement;

  /** Where the window shows the open projects. */
  readonly projectSlots: ProjectSlots;

  /** Agent controls and marks; they sit in the row of the open session. */
  readonly sessionPlaces: SessionPlaces;

  private sessionMenu: SessionMenu | null = null;
  private frozenProfiles: ReadonlySet<string> = new Set();

  private pendingRender: (() => void) | null = null;

  private readonly documentValue: Document;

  private readonly projectName: HTMLElement;

  private readonly projectPath: HTMLElement;

  private readonly projectCount: HTMLElement;

  private readonly addButton: HTMLButtonElement;

  private readonly dialog: HTMLDialogElement;

  private openDialogHandler: (() => void) | null = null;

  private profileHandler: (() => void) | null = null;

  private selectHandler:
    | ((projectId: string, sessionId: string) => void)
    | null = null;

  constructor(
    private readonly root: HTMLElement,
    private readonly work: SessionWork,
    changeMode: (mode: WorkMode) => void,
  ) {
    const owner = root.ownerDocument;
    if (owner === null && typeof document === "undefined") {
      throw new Error("startClient requires a DOM document");
    }
    this.documentValue = owner ?? document;
    root.replaceChildren();

    const container = this.createElement("div");
    container.className = "client";
    container.dataset.view = "client";
    this.container = container;

    this.status = this.createElement("div");
    this.status.className = "client-connection";
    this.status.dataset.role = "connection";
    this.status.dataset.state = "connecting";
    this.status.setAttribute("role", "status");
    this.status.setAttribute("aria-live", "polite");

    this.detail = this.createElement("div");
    this.detail.className = "client-connection-detail";
    this.detail.dataset.role = "connection-detail";
    this.detail.hidden = true;

    const sidebar = this.createElement("aside");
    const content = this.createElement("div");
    content.className = "client-sidebar-content";
    sidebar.className = "client-sidebar";
    sidebar.dataset.role = "sidebar";
    sidebar.setAttribute("aria-label", "Сессии");

    const head = this.createElement("header");
    head.className = "sidebar-head";
    const brand = this.createElement("span");
    brand.className = "sidebar-brand";
    brand.textContent = "AConsole";
    if (typeof this.documentValue.createElementNS === "function") brand.prepend(glyph(this.documentValue, "prompt"));
    this.headActions = this.createElement("span");
    this.headActions.className = "sidebar-head-actions";
    // The layout is chosen in Settings → Appearance, for every project of the window.
    this.stopPrefs = watchUiPrefs((prefs) => { container.dataset.skin = prefs.layout; });
    this.headActions.append(this.status);
    head.append(brand, this.headActions);

    // The project is the parent row; its sessions hang under it.
    const project = this.createElement("section");
    project.className = "sidebar-project";
    const row = this.createElement("div");
    row.className = "project-row";
    const icon = this.createElement("span");
    icon.className = "project-icon";
    icon.setAttribute("aria-hidden", "true");
    this.projectSwitch = this.createElement("button");
    this.projectSwitch.type = "button";
    this.projectSwitch.className = "project-switch";
    this.projectSwitch.disabled = true;
    const text = this.createElement("span");
    text.className = "project-text";
    this.projectName = this.createElement("strong");
    this.projectName.className = "project-name";
    this.projectName.textContent = "Сессии";
    this.projectPath = this.createElement("span");
    this.projectPath.className = "client-project-path";
    this.projectPath.hidden = true;
    text.append(this.projectName, this.projectPath);
    const chevron = this.createElement("span");
    chevron.className = "project-chevron";
    chevron.setAttribute("aria-hidden", "true");
    this.projectSwitch.append(icon, text, chevron);
    this.projectCount = this.createElement("span");
    this.projectCount.className = "project-count";
    this.addButton = this.createElement("button");
    this.addButton.type = "button";
    this.addButton.className = "project-add";
    this.addButton.title = "Новая сессия";
    this.addButton.setAttribute("aria-label", "Новая сессия");
    this.addButton.hidden = true;
    this.addButton.addEventListener("click", () => { this.openDialogHandler?.(); });
    row.append(this.projectSwitch);
    const sessions = this.createElement("div");
    sessions.className = "sidebar-sessions-head";
    const label = this.createElement("span");
    label.textContent = "Сессии";
    sessions.append(label, this.projectCount, this.addButton);
    const modes = this.createElement("div");
    modes.className = "session-modes";
    modes.setAttribute("role", "group");
    modes.setAttribute("aria-label", "Режим работы");
    for (const mode of ["code", "docs"] as const) {
      const button = this.createElement("button");
      button.type = "button";
      button.dataset.mode = mode;
      button.textContent = MODE_NAMES[mode];
      button.addEventListener("click", () => { changeMode(mode); });
      this.modeButtons.set(mode, button);
      modes.append(button);
    }
    this.stopModeThumb = attachSegmentThumb(modes);
    this.sessionNav = this.createElement("div");
    this.sessionNav.className = "session-navigation";

    this.list = this.createElement("ul");
    this.list.className = "client-session-list";
    this.list.dataset.role = "session-list";
    const controls = this.createElement("div");
    controls.className = "session-controls";
    const marks = this.createElement("div");
    marks.className = "session-marks";
    this.sessionPlaces = { controls, marks };
    this.archivedBox = this.createElement("details");
    this.archivedBox.className = "client-archived";
    this.archivedBox.hidden = true;
    const archivedHead = this.createElement("summary");
    archivedHead.textContent = "Архив ";
    this.archivedCount = this.createElement("span");
    this.archivedCount.className = "project-count";
    archivedHead.append(this.archivedCount);
    this.archivedList = this.createElement("ul");
    this.archivedList.className = "client-session-list";
    this.archivedList.dataset.role = "archived-list";
    this.archivedBox.append(archivedHead, this.archivedList);
    const rows = this.createElement("div");
    rows.className = "session-scroll";
    rows.append(this.list, this.archivedBox);
    project.append(row, sessions, modes, rows);
    this.projectSlots = { section: project, row, pick: this.projectSwitch };

    this.workspaceHost = this.createElement("section");
    this.workspaceHost.className = "sidebar-workspace";
    this.workspaceHost.setAttribute("aria-label", "Токены и индекс");

    this.limitsHost = this.createElement("section");
    this.limitsHost.className = "client-sidebar-limits";
    const projects = this.createElement("div");
    projects.className = "sidebar-projects";
    projects.append(project);
    content.append(head, projects);
    sidebar.append(content, this.workspaceHost, this.limitsHost);

    this.shellHost = this.createElement("div");
    this.shellHost.className = "client-shell";
    this.shellHost.dataset.role = "shell-host";

    this.dialog = this.createElement("dialog");
    this.dialog.className = "session-dialog";
    this.dialog.dataset.role = "create-session";
    this.dialog.setAttribute("aria-label", "Новая сессия");
    this.dialog.addEventListener("click", (event) => {
      if (event.target === this.dialog) this.closeDialog();
    });

    const main = this.createElement("div");
    main.className = "client-main";
    this.approvalHost = this.createElement("div");
    this.approvalHost.className = "client-approval";
    main.append(this.shellHost, this.approvalHost);

    const toggle = this.createElement("button");
    toggle.type = "button";
    toggle.className = "workspace-toggle";
    toggle.setAttribute("aria-expanded", "true");
    const updateToggle = (): void => {
      const folded = sidebar.dataset.folded === "true";
      toggle.textContent = `${folded ? "▸" : "▾"} ${this.projectName.textContent} · Сессии`;
      toggle.setAttribute("aria-expanded", String(!folded));
    };
    toggle.addEventListener("click", () => {
      sidebar.dataset.folded = String(sidebar.dataset.folded !== "true");
      updateToggle();
    });
    updateToggle();
    container.append(this.detail, toggle, sidebar, main, this.dialog);
    root.append(container);
  }

  setSelectHandler(
    handler: (projectId: string, sessionId: string) => void,
  ): void {
    this.selectHandler = handler;
  }

  setWaitingHandler(handler: (sessionId: string) => void): void {
    this.waitingHandler = handler;
  }

  showProject(projectRoot: string | null): void {
    if (projectRoot === null) return;
    const trimmed = projectRoot.replace(/\/+$/, "");
    const cut = trimmed.lastIndexOf("/");
    this.projectName.textContent = projectNameOf(projectRoot);
    const toggle = this.projectName.closest?.(".client")?.querySelector(".workspace-toggle");
    if (toggle) toggle.textContent = `▾ ${this.projectName.textContent} · Сессии`;
    // The path is clipped from the left (rtl); the LRM keeps its slashes in place.
    this.projectPath.textContent = `\u200e${cut <= 0 ? "/" : trimmed.slice(0, cut)}\u200e`;
    this.projectPath.title = projectRoot;
    this.projectPath.hidden = false;
    this.projectSwitch.title = `${projectRoot} — список проектов`;
  }

  setSessionActions(actions: SessionActions, profiles: readonly string[]): void {
    this.sessionMenu = new SessionMenu(this.documentValue, actions, profiles, (text) => {
      this.detail.textContent = text;
      this.detail.hidden = false;
      setTimeout(() => { if (this.detail.textContent === text) this.detail.hidden = true; }, 6000);
    }, () => {
      const pending = this.pendingRender;
      this.pendingRender = null;
      pending?.();
    });
    this.sessionMenu.frozen = this.frozenProfiles;
    this.container.append(this.sessionMenu.element);
  }

  /** "Add agent profile" lives inside the new-session dialog. */
  setProfileHandler(show: () => void): void {
    this.profileHandler = show;
    this.dialog.querySelector<HTMLElement>(".session-dialog-add")?.removeAttribute("hidden");
  }

  showEmptyWorkspace(): void {
    this.shellHost.querySelector(".workspace-empty")?.remove();
    const prompt = this.createElement("div");
    prompt.className = "workspace-empty";
    const title = this.createElement("strong");
    title.textContent = this.work.selected === "docs" ? "Документация" : "Сессия не открыта";
    const text = this.createElement("p");
    text.textContent = this.work.selected === "docs"
      ? "Создайте сессию для документации или перенесите существующую через меню «…»."
      : "Создайте сессию или выберите её на боковой панели.";
    const button = this.createElement("button");
    button.type = "button";
    button.textContent = this.work.selected === "docs" ? "Новая сессия документации" : "Новая сессия";
    button.addEventListener("click", () => { this.openDialogHandler?.(); });
    prompt.append(title, text, button);
    this.shellHost.append(prompt);
  }

  setCreateHandler(
    profiles: readonly string[],
    create: (title: string, profileId: string) => Promise<void>,
    web = false,
  ): void {
    const form = this.createElement("form");
    form.method = "dialog";
    const heading = this.createElement("h2");
    heading.textContent = "Новая сессия";
    const where = this.createElement("p");
    where.className = "session-dialog-where";
    const addProfile = this.createElement("button");
    addProfile.type = "button";
    addProfile.className = "session-dialog-add";
    addProfile.textContent = "+ Добавить профиль агента";
    addProfile.hidden = this.profileHandler === null;
    addProfile.addEventListener("click", () => {
      this.closeDialog();
      this.profileHandler?.();
    });
    const cancel = this.createElement("button");
    cancel.type = "button";
    cancel.className = "session-dialog-cancel";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => { this.closeDialog(); });
    const actions = this.createElement("div");
    actions.className = "session-dialog-actions";

    if (profiles.length === 0 && !web) {
      const note = this.createElement("p");
      note.textContent = "Чтобы создать сессию, добавьте профиль агента.";
      actions.append(cancel);
      form.append(heading, note, addProfile, actions);
      this.dialog.append(form);
      this.enableDialog(where, () => cancel);
      return;
    }

    const titleLabel = this.createElement("label");
    titleLabel.textContent = "Название сессии";
    const title = this.createElement("input");
    title.required = true;
    title.placeholder = "О чём эта сессия?";
    title.autocomplete = "off";
    titleLabel.append(title);
    const profileLabel = this.createElement("label");
    profileLabel.textContent = "Агент";
    const profile = this.createElement("select");
    // Without it the options of the list become a part of its name.
    profile.setAttribute("aria-label", "Агент");
    profileLabel.append(profile);
    for (const id of profiles) {
      const option = this.createElement("option");
      option.value = id;
      option.textContent = id;
      profile.append(option);
    }
    if (web) {
      const option = this.createElement("option");
      option.value = WEB_PROFILE;
      option.textContent = "Web — сайты в вашем браузере";
      profile.append(option);
    }
    const about = this.createElement("p");
    about.className = "session-dialog-where";
    about.textContent = "Встроенный агент AConsole: ведёт диалог с Gemini, Perplexity, ChatGPT и другими " +
      "сайтами в ваших аккаунтах. Сайт выбирается с первым вопросом.";
    const adapt = (): void => {
      const own = profile.value === WEB_PROFILE;
      about.hidden = !own;
      title.required = !own;
      title.placeholder = own ? "Необязательно: возьмётся из первого вопроса" : "О чём эта сессия?";
    };
    profile.addEventListener("change", adapt);
    adapt();
    const agentRow = this.createElement("div");
    agentRow.className = "session-dialog-agent";
    agentRow.append(profileLabel, addProfile);
    const submit = this.createElement("button");
    submit.type = "submit";
    submit.className = "session-dialog-submit";
    submit.textContent = "Создать сессию";
    const error = this.createElement("div");
    error.setAttribute("role", "alert");
    actions.append(cancel, submit);
    form.append(heading, where, agentRow, about, titleLabel, error, actions);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      if (this.status.dataset.state !== "ready") {
        error.textContent = "Проект ещё не подключён. Попробуйте через несколько секунд.";
        return;
      }
      error.textContent = "";
      submit.disabled = true;
      const name = title.value.trim() || (profile.value === WEB_PROFILE ? WEB_TITLE : "");
      void create(name, profile.value).then(
        () => { title.value = ""; this.closeDialog(); },
        (cause: unknown) => { error.textContent = messageOf(cause); },
      ).finally(() => { submit.disabled = false; });
    });
    this.dialog.append(form);
    this.enableDialog(where, () => title);
  }

  setConnection(state: ClientConnectionState, error: string | null): void {
    this.status.dataset.state = state;
    const prefix = this.createElement("span");
    prefix.className = "sr-only";
    prefix.textContent = "Связь: ";
    const label = this.createElement("span");
    label.textContent = CONNECTION_LABELS[state];
    this.status.replaceChildren(prefix, label);
    this.detail.textContent = error ?? "";
    this.detail.hidden = error === null;
    if (error !== null) {
      this.detail.dataset.state = state;
    } else {
      delete this.detail.dataset.state;
    }
  }

  setFrozen(profiles: ReadonlySet<string>): void {
    this.frozenProfiles = profiles;
    if (this.sessionMenu !== null) this.sessionMenu.frozen = profiles;
  }

  /** The batches of fixes go right under the live sessions. */
  placeFixes(node: HTMLElement): void {
    this.list.after(node);
  }

  renderSessions(
    rows: readonly SessionRecord[],
    activeSessionId: string | null,
    activity: SessionActivity = {
      running: new Map(), waiting: () => 0, coverage: () => undefined,
    },
  ): void {
    if (this.sessionMenu?.renaming === true) {
      this.pendingRender = () => { this.renderSessions(rows, activeSessionId, activity); };
      return;
    }
    const live: HTMLElement[] = [];
    const archived: HTMLElement[] = [];
    const alerts = { code: 0, docs: 0 };
    for (const row of rows) {
      const mode = this.work.mode(row.sessionId);
      if (mode !== this.work.selected) {
        if (row.status !== "archived") {
          alerts[mode] += activity.waiting(row.sessionId) || (activity.web?.(row.sessionId)?.action ? 1 : 0);
        }
        continue;
      }
      const item = this.sessionItem(row, activeSessionId, activity);
      (row.status === "archived" ? archived : live).push(item);
    }
    for (const [mode, button] of this.modeButtons) {
      const count = alerts[mode];
      button.setAttribute("aria-pressed", String(mode === this.work.selected));
      button.setAttribute("aria-label", count ? `${MODE_NAMES[mode]}. Ждут ответа: ${count}` : MODE_NAMES[mode]);
      button.textContent = count ? `${MODE_NAMES[mode]} · ${count}` : MODE_NAMES[mode];
      button.title = count ? `Ждут ответа: ${count}` : MODE_NAMES[mode];
    }
    this.projectCount.textContent = live.length === 0 ? "" : String(live.length);
    if (live.length === 0) {
      const empty = this.createElement("li");
      empty.className = "client-empty";
      empty.textContent = archived.length === 0 ? "Сессий пока нет" : "Нет активных сессий";
      live.push(empty);
    }
    // Rows have controls to keep the focus on only with the session menu.
    const before = this.sessionMenu === null ? null : this.sessionOrder();
    this.placeRows(this.list, live);
    this.placeRows(this.archivedList, archived);
    if (before !== null) this.keepFocus(before);
    this.archivedCount.textContent = String(archived.length);
    this.archivedBox.hidden = archived.length === 0;
  }

  /** The session rows and which control of which row has the focus, before a render. */
  private sessionOrder(): { ids: string[]; focused: string | null; kind: string } {
    // No ``instanceof HTMLElement``: the client also runs on documents without that global.
    const active = this.documentValue.activeElement as HTMLElement | null | undefined;
    const inside = active != null && typeof active.closest === "function" &&
      this.root.contains(active);
    const row = inside ? active.closest<HTMLElement>(".client-session") : null;
    return {
      ids: Array.from(this.root.querySelectorAll<HTMLElement>(".client-session"),
        (item) => item.dataset.sessionId ?? ""),
      focused: row?.dataset.sessionId ?? null,
      kind: inside && active.classList.contains("client-session-more")
        ? ".client-session-more" : ".client-session-button",
    };
  }

  /**
   * A render replaces the row controls: the focus goes to the same control of
   * the same row, or after a menu command to the nearest row, or to "+".
   */
  private keepFocus(before: ReturnType<ClientView["sessionOrder"]>): void {
    const active = this.documentValue.activeElement as Element | null | undefined;
    if (active === undefined) return;
    if (active !== null && active !== this.documentValue.body && active.isConnected) return;
    const acted = this.sessionMenu?.takeActedOn() ?? null;
    const lost = before.focused ?? acted;
    if (lost === null) return;
    const at = before.ids.indexOf(lost);
    const order = [lost, ...before.ids.slice(at + 1),
      ...before.ids.slice(0, Math.max(0, at)).reverse()];
    for (const id of order) {
      const item = this.root.querySelector<HTMLElement>(
        `.client-session[data-session-id="${CSS.escape(id)}"]`);
      if (item === null || item.closest("[hidden]") !== null) continue;
      const target = item.querySelector<HTMLElement>(
        id === lost ? before.kind : ".client-session-button");
      if (target !== null) { target.focus(); return; }
    }
    this.addButton.focus();
  }

  /**
   * Show the rows without taking the open one out of the page: its agent list
   * may be unfolded, and a control in it may have the focus.
   */
  private placeRows(list: HTMLElement, rows: readonly HTMLElement[]): void {
    const index = rows.findIndex((row) => row.parentElement === list);
    const kept = rows[index];
    if (this.sessionMenu === null || kept === undefined) {
      list.replaceChildren(...rows);
      return;
    }
    for (const child of Array.from(list.children)) if (child !== kept) child.remove();
    kept.before(...rows.slice(0, index));
    kept.after(...rows.slice(index + 1));
  }

  /** The row that already holds the controls of this session, or a new one. */
  private sessionHolder(sessionId: string, active: boolean): HTMLElement {
    const { controls, marks } = this.sessionPlaces;
    const held = controls.parentElement;
    if (active && held?.dataset.sessionId === sessionId) {
      held.querySelector(".client-session-row")?.remove();
      return held;
    }
    const item = this.createElement("li");
    if (active) {
      if (this.sessionMenu !== null) item.append(marks, controls);
      item.append(this.sessionNav);
    }
    return item;
  }

  private sessionItem(
    row: SessionRecord,
    activeSessionId: string | null,
    activity: SessionActivity,
  ): HTMLElement {
    const agent = activity.running.get(row.sessionId);
    const waiting = activity.waiting(row.sessionId);
    const web = row.web === true ? activity.web?.(row.sessionId) : undefined;
    const item = this.sessionHolder(row.sessionId, row.sessionId === activeSessionId);
    const line = this.createElement("div");
    line.className = "client-session-row";
    item.className = "client-session";
    item.dataset.sessionId = row.sessionId;
    item.dataset.projectId = row.projectId;
    item.dataset.status = row.status;
    item.dataset.running = String(agent !== undefined);
    item.dataset.busy = String(agent?.busy === true);
    item.dataset.waiting = String(waiting > 0);
    if (row.web === true) {
      // The dialog is always at hand; it works while a question is on its way.
      item.dataset.web = "true";
      item.dataset.running = String(row.status !== "archived");
      item.dataset.busy = String(web?.busy === true && !web.action);
      item.dataset.waiting = String(web?.action === true);
    }
    if (row.sessionId === activeSessionId) {
      item.dataset.active = "true";
    }

    const button = this.createElement("button");
    button.type = "button";
    button.className = "client-session-button";
    button.dataset.role = "session";
    button.dataset.sessionId = row.sessionId;
    button.dataset.projectId = row.projectId;
    button.dataset.status = row.status;
    button.textContent = row.title;
    const dialog = web === undefined ? "Web · задайте первый вопрос"
      : `Web · ${web.site}${web.text ? ` · ${web.text}` : ""}`;
    button.title = row.web === true
      ? `${row.title} · ${row.status === "archived" ? "в архиве" : dialog}`
      : agent === undefined
      ? `${row.title} · ${row.status === "archived" ? "в архиве" : "агент остановлен"}`
      : `${row.title} · ${agent.profile} ${agent.busy ? "работает" : "ждёт ввода"}`;
    button.setAttribute(
      "aria-current",
      row.sessionId === activeSessionId ? "true" : "false",
    );
    button.addEventListener("click", (): void => {
      this.selectHandler?.(row.projectId, row.sessionId);
    });
    button.addEventListener("dblclick", (): void => {
      this.sessionMenu?.rename({
        sessionId: row.sessionId, title: row.title, archived: row.status === "archived",
        running: agent !== undefined, profile: agent?.profile, web: row.web, item, anchor: button,
      });
    });

    line.append(button);
    if (row.web === true && row.status !== "archived") {
      const meta = this.createElement("span");
      meta.className = "client-session-meta";
      meta.textContent = dialog;
      line.append(meta);
    } else if (waiting > 0) {
      const wait = this.createElement("button");
      wait.type = "button";
      wait.className = "client-session-wait";
      wait.textContent = `Ждёт разрешения · ${waiting}`;
      wait.title = "Показать запрос";
      wait.addEventListener("click", () => { this.waitingHandler?.(row.sessionId); });
      line.append(wait);
    } else if (agent !== undefined) {
      const meta = this.createElement("span");
      meta.className = "client-session-meta";
      const frozen = activity.frozen?.has(agent.profile) === true;
      const state = this.createElement("span");
      state.className = "client-session-state";
      state.textContent = frozen ? `🔒 ${agent.profile} · занят исправлениями`
        : `${agent.profile} · ${agent.busy ? "работает…" : "ожидает"}`;
      meta.append(state);
      if (frozen) {
        item.dataset.frozen = "true";
        meta.title = `${agent.profile} сейчас исправляет замечания проекта: ввод, запуск и остановка заблокированы`;
      }
      const cover = activity.coverage(row.sessionId);
      if (cover !== undefined) {
        const mark = this.createElement("span");
        mark.className = "client-session-cover";
        if (typeof this.documentValue.createElementNS === "function") mark.append(glyph(this.documentValue, "shield"));
        mark.dataset.state = cover.state;
        const text = COVERAGE_TEXT[cover.state] ?? cover.state;
        mark.title = cover.detail ? `${text}: ${cover.detail}` : text;
        mark.setAttribute("role", "img");
        mark.setAttribute("aria-label", mark.title);
        meta.append(mark);
      }
      line.append(meta);
    }
    if (this.sessionMenu !== null) {
      const menu = this.sessionMenu;
      const more = this.createElement("button");
      more.type = "button";
      more.className = "client-session-more";
      more.setAttribute("aria-label", `Управление сессией ${row.title}`);
      more.setAttribute("aria-haspopup", "menu");
      more.setAttribute("aria-expanded", String(menu.openFor === row.sessionId));
      more.title = "Управление агентом, режимом и сессией";
      const target = {
        documentation: this.work.mode(row.sessionId) === "docs",
        sessionId: row.sessionId, title: row.title, archived: row.status === "archived",
        running: agent !== undefined, profile: agent?.profile, web: row.web, item, anchor: more,
      };
      more.addEventListener("click", (event) => {
        event.stopPropagation();
        menu.open(target);
      });
      more.addEventListener("keydown", (event) => { menu.keyOpen(event, target); });
      // A property, not a listener: the row of the open session is used again.
      item.oncontextmenu = (event) => {
        if (menu.renaming) return;
        event.preventDefault();
        menu.open({ ...target, point: { x: event.clientX, y: event.clientY } });
      };
      line.append(more);
    }
    if (item.children.length === 0) item.append(line);
    else item.prepend(line);
    return item;
  }

  dispose(): void {
    this.stopPrefs();
    this.stopModeThumb();
    this.sessionMenu?.dispose();
    this.selectHandler = null;
    this.openDialogHandler = null;
    this.profileHandler = null;
    this.root.replaceChildren();
  }

  private enableDialog(where: HTMLElement, focus: () => HTMLElement): void {
    this.addButton.hidden = false;
    this.openDialogHandler = (): void => {
      where.textContent = `${MODE_NAMES[this.work.selected]} · ${this.projectName.textContent}`;
      if (typeof this.dialog.showModal === "function") {
        if (!this.dialog.open) this.dialog.showModal();
      } else {
        this.dialog.setAttribute("open", "");
      }
      focus().focus();
    };
  }

  private closeDialog(): void {
    if (typeof this.dialog.close === "function") this.dialog.close();
    else this.dialog.removeAttribute("open");
  }

  private createElement<K extends keyof HTMLElementTagNameMap>(
    tag: K,
  ): HTMLElementTagNameMap[K] {
    return this.documentValue.createElement(tag);
  }
}

function projectNameOf(root: string): string {
  const trimmed = root.replace(/\/+$/, "");
  return trimmed.slice(trimmed.lastIndexOf("/") + 1) || "/";
}

function createHandle(application: ClientApplication): ClientHandle {
  return {
    application,
    root: application.rootElement,
    store: application.store,
    client: application.client,
    shell: application.shell,
    get state(): ClientConnectionState {
      return application.state;
    },
    get connectionState(): ClientConnectionState {
      return application.connectionState;
    },
    get error(): string | null {
      return application.error;
    },
    connectAndLoadSnapshot: (): Promise<void> =>
      application.connectAndLoadSnapshot(),
    reconnect: (): Promise<void> => application.reconnect(),
    dispose: (): void => application.dispose(),
  };
}

function normalizeBootstrap(bootstrap: ClientBootstrap): NormalizedBootstrap {
  const root = asRecord(bootstrap);
  if (root === null) {
    throw new TypeError("ClientBootstrap must be an object");
  }
  const endpoint = asRecord(root["endpoint"]);
  const transport = asRecord(root["transport"]);
  const auth = asRecord(root["auth"]);
  const session = asRecord(root["session"]);
  const principal = asRecord(root["principal"]);
  const project = asRecord(root["project"]);
  const sources = [
    root,
    endpoint,
    transport,
    auth,
    session,
    principal,
    project,
    asRecord(root["bootstrap"]),
  ];

  const directUrl = firstText(sources, [
    "wsUrl",
    "ws_url",
    "websocketUrl",
    "websocket_url",
    "url",
  ]);
  const endpointText =
    typeof root["endpoint"] === "string" ? root["endpoint"] : null;
  const baseUrl = firstText(sources, ["baseUrl", "base_url"]);
  const rawUrl =
    directUrl ??
    endpointText ??
    (baseUrl === null ? null : websocketUrlFromBase(baseUrl));
  if (rawUrl === null) {
    throw new TypeError("ClientBootstrap requires a WebSocket URL");
  }
  const url = normalizeWebSocketUrl(rawUrl);

  const token =
    firstText(sources, [
      "token",
      "accessToken",
      "access_token",
      "bearer",
    ]) ?? null;
  const projectText =
    typeof root["project"] === "string" ? root["project"] : null;
  const projectId =
    firstText(sources, ["projectId", "project_id", "project"]) ??
    projectText ??
    queryParameter(url, "project_id") ??
    queryParameter(url, "projectId");
  if (projectId === null || projectId.length === 0) {
    throw new TypeError("ClientBootstrap requires a project id");
  }

  return {
    url: withContext(url, token, projectId),
    projectId,
    token,
    autoReconnect:
      readBoolean(root, ["autoReconnect", "auto_reconnect"]) ?? true,
    reconnectDelayMs:
      readNumber(root, ["reconnectDelayMs", "reconnect_delay_ms"]) ??
      DEFAULT_RECONNECT_DELAY_MS,
    requestTimeoutMs: readPositiveNumber(root, [
      "requestTimeoutMs",
      "request_timeout_ms",
    ]),
    helloTimeoutMs: readPositiveNumber(root, [
      "helloTimeoutMs",
      "hello_timeout_ms",
    ]),
  };
}

function normalizeWebSocketUrl(value: string): string {
  const trimmed = value.trim();
  if (trimmed.length === 0) {
    throw new TypeError("WebSocket URL must not be empty");
  }
  if (/^https:\/\//i.test(trimmed)) {
    return `wss://${trimmed.slice("https://".length)}`;
  }
  if (/^http:\/\//i.test(trimmed)) {
    return `ws://${trimmed.slice("http://".length)}`;
  }
  if (/^wss?:\/\//i.test(trimmed)) {
    return trimmed;
  }
  throw new TypeError(`unsupported WebSocket URL: ${trimmed}`);
}

function websocketUrlFromBase(base: string): string {
  const trimmed = base.replace(/\/+$/, "");
  return trimmed.endsWith("/ws") ? trimmed : `${trimmed}/ws`;
}

function withContext(
  url: string,
  token: string | null,
  projectId: string,
): string {
  let next = url;
  if (token !== null && token.length > 0 && !hasQueryParameter(next, "token")) {
    next = appendQuery(next, "token", token);
  }
  if (
    !hasQueryParameter(next, "project_id") &&
    !hasQueryParameter(next, "projectId")
  ) {
    next = appendQuery(next, "project_id", projectId);
  }
  return next;
}

function appendQuery(url: string, name: string, value: string): string {
  const hash = url.indexOf("#");
  const head = hash === -1 ? url : url.slice(0, hash);
  const tail = hash === -1 ? "" : url.slice(hash);
  const separator = head.includes("?") ? "&" : "?";
  return `${head}${separator}${encodeURIComponent(name)}=${encodeURIComponent(value)}${tail}`;
}

function hasQueryParameter(url: string, name: string): boolean {
  return queryParameter(url, name) !== null;
}

function queryParameter(url: string, name: string): string | null {
  const start = url.indexOf("?");
  if (start === -1) {
    return null;
  }
  const hash = url.indexOf("#", start);
  const query = url.slice(start + 1, hash === -1 ? undefined : hash);
  for (const pair of query.split("&")) {
    if (pair.length === 0) {
      continue;
    }
    const separator = pair.indexOf("=");
    const rawName = separator === -1 ? pair : pair.slice(0, separator);
    let decoded: string;
    try {
      decoded = decodeURIComponent(rawName);
    } catch {
      continue;
    }
    if (decoded === name) {
      return separator === -1 ? "" : pair.slice(separator + 1);
    }
  }
  return null;
}

function firstText(
  sources: readonly (Readonly<Record<string, unknown>> | null)[],
  names: readonly string[],
): string | null {
  for (const source of sources) {
    const value = readText(source, names);
    if (value !== null && value.length > 0) {
      return value;
    }
  }
  return null;
}

function readText(
  source: Readonly<Record<string, unknown>> | null,
  names: readonly string[],
): string | null {
  if (source === null) {
    return null;
  }
  for (const name of names) {
    const value = source[name];
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

function readNumber(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): number | null {
  for (const name of names) {
    const value = source[name];
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return value;
    }
  }
  return null;
}

function readPositiveNumber(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): number | undefined {
  const value = readNumber(source, names);
  return value === null || value <= 0 ? undefined : value;
}

function readBoolean(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): boolean | null {
  for (const name of names) {
    const value = source[name];
    if (typeof value === "boolean") {
      return value;
    }
  }
  return null;
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message.length > 0) {
    return error.message;
  }
  if (typeof error === "string" && error.length > 0) {
    return error;
  }
  const record = asRecord(error);
  if (record === null) {
    return "Не удалось подключиться";
  }
  const direct = readText(record, ["message", "reason", "code"]);
  if (direct !== null) {
    return direct;
  }
  const data = asRecord(record["data"]);
  const nested = data === null ? null : readText(data, ["message", "reason"]);
  if (nested !== null) {
    return nested;
  }
  const nestedError = asRecord(record["error"]);
  const nestedMessage =
    nestedError === null ? null : readText(nestedError, ["message", "reason"]);
  return nestedMessage ?? "Не удалось подключиться";
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function windowBootstrap(): ClientBootstrap | null {
  if (typeof window === "undefined") {
    return null;
  }
  const candidate = (window as unknown as Record<string, unknown>)[
    "__ACONSOLE_BOOTSTRAP__"
  ];
  return asRecord(candidate) as ClientBootstrap | null;
}

function asProfiles(value: unknown): readonly string[] {
  return Array.isArray(value) ? value.filter((id): id is string => typeof id === "string") : [];
}

function asDetectedAgents(value: unknown): readonly DetectedAgent[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((entry: unknown) => {
    const row = asRecord(entry);
    const name = row?.["name"];
    const executable = row?.["executable"];
    return typeof name === "string" && typeof executable === "string"
      ? [{ name, executable }] : [];
  });
}

async function bootPage(root: HTMLElement): Promise<void> {
  const supplied = windowBootstrap();
  if (supplied !== null) {
    boot(root, supplied);
    return;
  }
  const workbench = new Workbench(root, loadPage, (host, { page, project, layout, waiting, projects }) => {
    const id = project.project_id;
    const application = new ClientApplication(host, {
      wsUrl: `${page.wsUrl}?project_id=${encodeURIComponent(id)}&epoch=${project.epoch ?? ""}`,
      projectId: id, projectRoot: project.root, setup: true,
      profiles: page.profiles, agents: page.agents, place: layout.place(id),
      onPlace: (place) => { layout.remember(id, place); }, onWaiting: waiting, projects,
    });
    void application.connectAndLoadSnapshot();
    return {
      slots: application.projectSlots,
      dispose: () => { application.dispose(); },
      touch: () => { void application.client.request("project.touch").catch(() => {}); },
    };
  });
  try {
    await workbench.connect();
  } catch (error) {
    workbench.dispose();
    root.textContent = `AConsole could not start: ${messageOf(error)}`;
  }
}

async function loadPage(): Promise<PageData> {
  const response = await fetch("/bootstrap", { credentials: "same-origin" });
  if (!response.ok) {
    throw new Error(`daemon bootstrap returned HTTP ${response.status}`);
  }
  const value = asRecord(await response.json() as unknown);
  if (value === null || typeof value["wsUrl"] !== "string") {
    throw new Error("daemon bootstrap is invalid");
  }
  const wsUrl = new URL(value["wsUrl"], location.href);
  if (wsUrl.origin !== location.origin) {
    throw new Error("daemon WebSocket URL is outside this origin");
  }
  wsUrl.protocol = wsUrl.protocol === "https:" ? "wss:" : "ws:";
  return {
    wsUrl: wsUrl.href,
    projectId: typeof value["projectId"] === "string" ? value["projectId"] : null,
    profiles: asProfiles(value["profiles"]),
    agents: asDetectedAgents(value["agents"]),
  };
}

const app =
  typeof document === "undefined" ||
  typeof document.querySelector !== "function"
    ? null
    : document.querySelector("#app");
if (app !== null) {
  // The skin first: skins.css keeps the page hidden until data-mode is set.
  applyUiPrefs(document.documentElement, uiPrefs());
  new BuildWatch(window).start();
  void bootPage(app as HTMLElement);
}
