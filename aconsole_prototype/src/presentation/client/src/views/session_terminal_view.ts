import "@xterm/xterm/css/xterm.css";
import type { WsClient } from "../transport/ws_client";
import type { DiagnosticsFilter } from "../store/project_state_follower";
import { uiPrefs } from "../store/ui_prefs";
import type { UsageSlice } from "./usage_report_model";
import { AgentDialogView, MAX_MESSAGE_BYTES, type DialogSnapshot } from "./agent_dialog_view";
import { GlassSwitch } from "../ui/glass";
import { AgentUsageSidebar } from "./agent_usage_sidebar";
import { ProjectBeacons } from "./project_beacons";
import { handleOutput, parseUuid, TerminalView } from "./terminal_view";

interface TerminalStatus {
  readonly pty_id: string | null;
  readonly profile_id: string | null;
  readonly running: boolean;
  readonly exit_code: number | null;
  /** How the CLI reaches the project state: `full`, `commands`, `none`. */
  readonly project_state: string | null;
  readonly dialog?: DialogSnapshot;
}

const LIMITED: Readonly<Record<string, string>> = {
  commands: "Состояние проекта агенту доступно только командой aconsole",
  none: "Агент не видит состояние проекта AConsole",
};

function readStatus(raw: unknown): TerminalStatus {
  if (typeof raw !== "object" || raw === null ||
    !("running" in raw) || typeof raw.running !== "boolean" ||
    !("pty_id" in raw) || (raw.pty_id !== null && typeof raw.pty_id !== "string") ||
    !("profile_id" in raw) || (raw.profile_id !== null && typeof raw.profile_id !== "string") ||
    !("exit_code" in raw) || (raw.exit_code !== null && typeof raw.exit_code !== "number")) {
    throw new Error("Invalid response from the terminal service");
  }
  return { running: raw.running, pty_id: raw.pty_id, profile_id: raw.profile_id, exit_code: raw.exit_code,
    dialog: "dialog" in raw && typeof raw.dialog === "object" && raw.dialog !== null ? raw.dialog as DialogSnapshot : undefined,
    project_state: "project_state" in raw && typeof raw.project_state === "string" ? raw.project_state : null };
}

function errorMessage(error: unknown): string {
  return error !== null && typeof error === "object" &&
    "message" in error && typeof error.message === "string"
    ? error.message : String(error);
}

/** Agents a person stopped on this page: their exit code is not a failure. */
const stoppedByPerson = new Set<string>();

export function markStopped(ptyId: string): void {
  stoppedByPerson.add(ptyId);
}

/** SIGHUP, SIGINT and SIGTERM end an agent on request, also before a page reload. */
const REQUESTED_EXITS: ReadonlySet<number> = new Set([0, -1, -2, -15, 129, 130, 143]);

/** Places in the row of the open session: the agent controls and the marks with a tooltip. */
export interface SessionPlaces {
  readonly controls: HTMLElement;
  readonly marks: HTMLElement;
}

/** The terminal fills its host; everything that controls the agent lives in the session row. */
export class SessionTerminalView {
  private readonly terminal: TerminalView;
  private readonly usage: AgentUsageSidebar;
  private readonly dialog: AgentDialogView;
  private readonly screen: HTMLElement;
  private readonly layout: HTMLElement;
  private unified = false;
  private modelsFor = "";
  /** When the model list was last asked for: a failed list is asked again a minute later. */
  private modelsAt = 0;
  private modelsFailed = "";
  private readonly status: HTMLElement;
  /** One button: it starts a stopped agent and stops a running one. */
  private readonly toggle: GlassSwitch;
  private readonly select: HTMLSelectElement;
  private readonly fault: HTMLElement;
  private readonly owned: readonly HTMLElement[];
  private readonly beacons: ProjectBeacons | null;
  private readonly unsubscribe: () => void;
  private readonly onState: () => void;
  private readonly input: { dispose(): void };
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly resizeObserver: ResizeObserver;
  private geometry: { cols: number; rows: number } = { cols: 80, rows: 24 };
  private active: string | null = null;
  private running = false;
  private busy = false;
  private polling: Promise<void> | null = null;
  /** A change was announced while a poll was in flight: that poll may predate it. */
  private pollAgain = false;
  private dialogRefresh: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;
  /** Why the last command, the last poll or the agent itself failed. */
  private commandError: string | null = null;
  private pollError: string | null = null;
  private exitError: string | null = null;
  /** An agent asked for from the session menu before the view was ready. */
  private wanted: string | null = null;
  /** What the sidebar knows of the running agent: mid-turn, or waiting for a person. */
  private activity: { busy: boolean; waiting: boolean } = { busy: false, waiting: false };
  /** CLI profiles an agent of a finding fix works with now: their terminals are frozen. */
  private frozen: ReadonlySet<string> = new Set();
  private readonly banner: HTMLElement;
  private readonly openFixes: () => void;

  constructor(
    host: HTMLElement,
    private readonly client: WsClient,
    private readonly session: string,
    profiles: readonly string[],
    places: SessionPlaces,
    openDiagnostics?: (filter: DiagnosticsFilter) => void,
    openUsage?: (slice: UsageSlice) => void,
  ) {
    const doc = host.ownerDocument;
    const toolbar = doc.createElement("div");
    toolbar.className = "terminal-toolbar";
    this.select = doc.createElement("select");
    this.select.setAttribute("aria-label", "Agent");
    this.select.title = "Agent";
    for (const name of profiles) {
      const option = doc.createElement("option");
      option.value = name;
      option.textContent = name;
      this.select.append(option);
    }
    this.select.addEventListener("change", () => { this.select.dataset.userChanged = "true"; this.updateButtons(); });
    this.toggle = new GlassSwitch(doc, "Агент сессии", "agent-switch");
    this.status = doc.createElement("span");
    this.status.className = "sr-only";
    this.status.setAttribute("role", "status");
    this.status.textContent = "Agent stopped.";
    if (profiles.length === 0) this.commandError = "Add an agent profile first.";
    this.fault = doc.createElement("span");
    this.fault.className = "session-mark";
    this.fault.dataset.mark = "agent";
    this.fault.setAttribute("role", "img");
    this.beacons = openDiagnostics ? new ProjectBeacons(doc, client, session, openDiagnostics) : null;
    const marks = this.beacons?.element ?? doc.createElement("span");
    marks.className = "project-beacons";
    marks.prepend(this.fault);
    toolbar.append(this.select, this.toggle.element, this.status);
    places.controls.append(toolbar);
    places.marks.append(marks);
    this.owned = [toolbar, marks];
    this.showFault();
    this.openFixes = () => { openDiagnostics?.("fixes"); };
    this.banner = doc.createElement("div");
    this.banner.className = "session-frozen";
    this.banner.setAttribute("role", "status");
    this.banner.hidden = true;
    const screen = doc.createElement("div");
    screen.className = "session-terminal";
    const layout = this.layout = doc.createElement("div");
    layout.className = "agent-session-layout";
    layout.append(screen);
    host.append(this.banner, layout);
    this.screen = screen;
    this.dialog = new AgentDialogView(layout, (command) => this.send(JSON.stringify(command) + "\n"));
    this.usage = new AgentUsageSidebar(layout, client, session, openUsage);
    this.terminal = new TerminalView(screen);
    this.unsubscribe = client.onBinary((frame) => {
      if (this.active === null) return;
      if (this.unified) {
        handleOutput(frame, this.active, { write: () => {
          // A notification only: the daemon reads the whole projection, so poll at most ~3 times a second.
          this.dialogRefresh ??= setTimeout(() => {
            this.dialogRefresh = null;
            if (this.polling) this.pollAgain = true;
            void this.refresh();
          }, 300);
        } });
      } else this.terminal.handleOutput(frame, this.active);
    });
    this.input = this.terminal.onData((text) => { if (!this.unified) this.send(text); });

    this.toggle.element.addEventListener("click", () => {
      if (this.busy) return;
      if (this.frozenProfile() !== null) { this.nudge(); return; }
      if (this.running) this.halt();
      else this.launch();
    });
    this.onState = client.onState((state) => {
      if (state !== "open") {
        this.active = null;
        this.running = false;
        this.updateButtons();
      } else {
        void this.refresh();
      }
    });
    this.resizeObserver = new ResizeObserver(() => {
      if (screen.clientWidth === 0 || screen.clientHeight === 0) return;
      const style = doc.defaultView?.getComputedStyle(screen);
      const insetX = parseFloat(style?.paddingLeft ?? "0") + parseFloat(style?.paddingRight ?? "0");
      const insetY = parseFloat(style?.paddingTop ?? "0") + parseFloat(style?.paddingBottom ?? "0");
      const drawn = screen.querySelector<HTMLElement>(".xterm-screen");
      const width = (drawn?.offsetWidth || this.geometry.cols * 9) / this.geometry.cols;
      const height = (drawn?.offsetHeight || this.geometry.rows * 19) / this.geometry.rows;
      const cols = Math.max(2, Math.floor((screen.clientWidth - insetX - 12) / width));
      const rows = Math.max(2, Math.floor((screen.clientHeight - insetY) / height));
      if (cols === this.geometry.cols && rows === this.geometry.rows) return;
      this.geometry = { cols, rows };
      this.terminal.resize(cols, rows);
      this.resizePty();
    });
    this.resizeObserver.observe(screen);
    this.timer = setInterval(() => { void this.refresh(); }, 1500);
    this.updateButtons();
    void this.refresh();
  }

  write(data: string | Uint8Array): void { this.terminal.write(data); }

  /** The sidebar reports the agent's turn and waiting permission requests. */
  setActivity(busy: boolean, waiting: boolean): void {
    if (busy === this.activity.busy && waiting === this.activity.waiting) return;
    this.activity = { busy, waiting };
    this.updateButtons();
  }

  /**
   * Freeze the terminal while a batch of finding fixes works with its CLI: no input, no
   * start or stop, no other profile or model chosen, no answers to its requests.
   */
  setFrozen(profiles: ReadonlySet<string>): void {
    const before = this.frozenProfile();
    this.frozen = profiles;
    const now = this.frozenProfile();
    if (before === now) return;
    this.banner.hidden = now === null;
    this.banner.replaceChildren();
    if (now !== null) {
      const text = this.banner.ownerDocument.createElement("span");
      text.textContent = `🔒 ${now} сейчас исправляет замечания проекта: ввод, запуск, остановка и ` +
        "выбор агента заблокированы, пока идёт партия. Поставьте её на паузу, чтобы вернуть управление.";
      const open = this.banner.ownerDocument.createElement("button");
      open.type = "button";
      open.textContent = "Открыть исправления";
      open.addEventListener("click", this.openFixes);
      this.banner.append(text, open);
    }
    this.updateButtons();
  }

  /** The frozen profile of this terminal: the running agent's or the one chosen to start. */
  private frozenProfile(): string | null {
    const profile = this.select.value;
    return profile && this.frozen.has(profile) ? profile : null;
  }

  /** Start an agent of this profile as soon as the view knows that none is running. */
  startAgent(profile: string): void {
    this.wanted = profile;
    this.startWanted();
  }

  dispose(): void {
    this.disposed = true;
    for (const element of this.owned) element.remove();
    clearInterval(this.timer);
    if (this.dialogRefresh !== null) clearTimeout(this.dialogRefresh);
    this.resizeObserver.disconnect();
    this.input.dispose();
    this.unsubscribe();
    this.onState();
    this.beacons?.dispose();
    this.dialog.dispose();
    this.usage.dispose();
    this.terminal.dispose();
  }

  private launch(): void {
    void this.perform(async () => {
      if (this.running) return;
      const result = readStatus(await this.client.request("pty.create", {
        session_id: this.session, profile_id: this.select.value, ...this.geometry, unified: uiPrefs().cliInterface === "unified",
      }));
      await this.attach(result);
      if (!this.disposed) { if (this.unified) this.dialog.focus(); else this.terminal.focus(); }
    });
  }

  private halt(): void {
    const id = this.active;
    if (id === null) return;
    markStopped(id);
    void this.perform(async () => {
      const result = readStatus(await this.client.request("pty.stop", {
        session_id: this.session, pty_id: id,
      }));
      this.showStopped(result);
    });
  }

  private startWanted(): void {
    const profile = this.wanted;
    if (profile === null || this.busy || this.disposed || this.client.state !== "open") return;
    this.wanted = null;
    if (this.running) return;
    if (this.frozen.has(profile)) {
      this.commandError = `${profile} занят исправлением замечаний`;
      this.showFault();
      return;
    }
    this.select.value = profile;
    this.select.dataset.userChanged = "true";
    this.launch();
  }

  /** The mark in the session row: hidden while nothing is wrong. */
  private showFault(): void {
    const text = this.commandError ?? this.pollError ?? this.exitError;
    this.fault.hidden = text === null;
    this.fault.title = text ?? "";
    this.fault.setAttribute("aria-label", text ?? "");
    if (text !== null && this.status.textContent !== text) this.status.textContent = text;
  }

  /** A poll leaves the controls usable; a command waits for the poll before it. */
  private refresh(): Promise<void> {
    if (this.disposed || this.busy || this.client.state !== "open") return Promise.resolve();
    this.polling ??= this.poll().finally(() => {
      this.polling = null;
      this.startWanted();
      if (this.pollAgain) { this.pollAgain = false; void this.refresh(); }
    });
    return this.polling;
  }

  private async poll(): Promise<void> {
    try {
      const result = readStatus(await this.client.request("pty.status", { session_id: this.session, unified: uiPrefs().cliInterface === "unified" }));
      if (this.disposed) return;
      if (result.profile_id && this.select.querySelectorAll("option").length) {
        const matches = Array.from(this.select.options).some((option) => option.value === result.profile_id);
        if (matches && (result.running || !this.select.dataset.userChanged)) {
          this.select.value = result.profile_id;
        }
      }
      // attach() presents the snapshot of a new process itself.
      if (result.pty_id === this.active || result.pty_id === null) this.presentDialog(result);
      if (result.pty_id !== this.active) {
        await this.attach(result);
      } else if (!result.running && this.active !== null) {
        this.showStopped(result);
      }
      this.pollError = null;
    } catch (error) {
      this.pollError = errorMessage(error);
    } finally {
      this.updateButtons();
      if (!this.disposed) this.showFault();
    }
  }

  private async attach(result: TerminalStatus): Promise<void> {
    if (this.disposed || result.pty_id === null) return;
    this.active = result.pty_id;
    this.presentDialog(result);
    this.terminal.reset();
    try {
      await this.client.request("pty.subscribe", { session_id: this.session, pty_id: this.active });
    } catch (error) {
      this.active = null;
      throw error;
    }
    if (!this.disposed) {
      this.running = result.running;
      this.beacons?.setAccess(result.running ? LIMITED[result.project_state ?? ""] ?? "" : "");
      if (this.running) {
        this.exitError = null;
        this.status.textContent = `${result.profile_id ?? "Agent"} running.`;
        this.resizePty();
      } else {
        this.showStopped(result);
      }
    }
  }

  private showStopped(result: TerminalStatus): void {
    if (this.disposed) return;
    this.running = false;
    this.presentDialog(result);
    this.beacons?.setAccess("");
    const text = result.exit_code === null
      ? "Agent stopped." : `Agent exited (code ${result.exit_code}).`;
    this.exitError = result.exit_code === null || REQUESTED_EXITS.has(result.exit_code) ||
      (result.pty_id !== null && stoppedByPerson.has(result.pty_id)) ? null : text;
    if (this.commandError === null && this.status.textContent !== text) this.status.textContent = text;
  }

  private async perform(action: () => Promise<void>): Promise<void> {
    if (this.busy || this.disposed) return;
    this.busy = true;
    this.commandError = null;
    this.updateButtons();
    try {
      await this.polling;
      if (!this.disposed) await action();
    } catch (error) {
      this.commandError = errorMessage(error);
    } finally {
      this.busy = false;
      this.updateButtons();
      if (!this.disposed) this.showFault();
      this.startWanted();
    }
  }

  private updateButtons(): void {
    if (this.disposed) return;
    this.usage.setAgent(this.select.value, this.running, this.activity.busy);
    const showStats = this.unified || (!this.running && uiPrefs().cliInterface === "unified");
    this.layout.dataset.stats = String(showStats);
    this.usage.setVisible(showStats);
    this.dialog.setState(this.running, this.frozenProfile() !== null || this.client.state !== "open");
    const connected = this.client.state === "open";
    // The thumb moves only with the state the server confirmed; a command in flight shows its own state.
    const error = this.commandError ?? this.exitError;
    const state = !connected ? "offline"
      : this.busy ? (this.running ? "stopping" : "starting")
      : this.running ? (this.activity.waiting ? "waiting" : this.activity.busy ? "busy" : "on")
      : error !== null ? "error" : "off";
    const frozen = this.frozenProfile();
    const blocked = frozen !== null || (this.running ? this.active === null : !this.select.value);
    this.toggle.set(state, !connected ? "сервер AConsole недоступен"
      : frozen !== null ? `${frozen} занят исправлением замечаний` : error ?? "", blocked);
    this.toggle.element.dataset.action = this.running ? "stop" : "start";
    this.select.disabled = this.busy || this.running || frozen !== null;
  }

  private presentDialog(result: TerminalStatus): void {
    // A session not started yet in the unified mode has no history: show an empty
    // conversation, not a black terminal that disappears at the first start.
    const dialog = result.dialog ??
      (!result.running && uiPrefs().cliInterface === "unified" ? {} : undefined);
    this.unified = dialog !== undefined;
    this.screen.hidden = this.unified;
    this.dialog.element.hidden = !this.unified;
    if (dialog) {
      this.dialog.render(dialog);
      this.usage.setDialog(dialog);
      const profile = result.profile_id ?? "";
      if (profile && this.modelsFor !== profile && (profile !== this.modelsFailed || Date.now() - this.modelsAt > 60_000)) {
        this.modelsFor = profile;
        this.modelsAt = Date.now();
        void this.client.request("fix.models", { profile_id: profile, refresh: false }).then((raw) => {
          if (!this.disposed && this.modelsFor === profile) {
            const catalog = raw as { items?: readonly { model_id: string }[] };
            const names = (catalog.items ?? []).map((item) => item.model_id);
            this.dialog.setModels(names);
            // An empty list is asked for again, at most once a minute.
            this.modelsFailed = names.length ? "" : profile;
            if (!names.length) this.modelsFor = "";
          }
        }).catch(() => {
          if (this.modelsFor === profile) { this.modelsFor = ""; this.modelsFailed = profile; }
        });
      }
    } else this.usage.setDialog({});
  }

  /** A blocked action shakes the banner, so the person sees why nothing happened. */
  private nudge(): void {
    this.banner.classList.remove("session-frozen-nudge");
    void this.banner.offsetWidth;
    this.banner.classList.add("session-frozen-nudge");
  }

  private resizePty(): void {
    if (this.running && this.active !== null) {
      void this.client.request("pty.resize", {
        session_id: this.session, pty_id: this.active, ...this.geometry,
      }).catch(() => {});
    }
  }

  private send(text: string): boolean {
    if (this.frozenProfile() !== null) {
      this.nudge();
      return false;
    }
    const id = !this.running || this.active === null ? null : parseUuid(this.active);
    if (id === null) return false;
    const payload = new TextEncoder().encode(text);
    if (this.unified && payload.length > MAX_MESSAGE_BYTES) return false;
    for (let offset = 0; offset < payload.length; offset += 32768) {
      const chunk = payload.subarray(offset, offset + 32768);
      const frame = new Uint8Array(17 + chunk.length);
      frame[0] = 0x02;
      frame.set(id, 1);
      frame.set(chunk, 17);
      if (!this.client.sendBinary(frame.buffer)) return false;
    }
    return true;
  }
}
