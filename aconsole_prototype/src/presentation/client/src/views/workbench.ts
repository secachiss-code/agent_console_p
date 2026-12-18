import {
  explain, isOpen, labelOf, remaining, type ProjectEntry,
} from "../store/project_list";
import { WorkbenchLayout } from "../store/workbench_layout";
import { ControlLink, type PageData } from "../transport/control_link";
import { ProjectPane, type PaneClient } from "./project_pane";
import type { CardActions } from "./project_card";
import { ProjectSwitcher } from "./project_switcher";
import { showSetupForm } from "./workspace_setup_view";
import { AppSettingsDialog } from "./appearance_settings";
import { applyUiPrefs, watchUiPrefs } from "../store/ui_prefs";

/** Two panes of at least 561 CSS px and the 1 px divider between them. */
export const PAIR_MIN_WIDTH = 1123;

const CONNECTION_TEXT = {
  connecting: "Подключение к AConsole…",
  connected: "AConsole подключён",
  lost: "Связь с AConsole потеряна, соединение восстанавливается",
  restored: "Связь с AConsole восстановлена",
} as const;

/** What the shell gives to the client of one project. */
export interface PaneContext {
  readonly page: PageData;
  readonly project: ProjectEntry;
  readonly layout: WorkbenchLayout;
  /** The number of permission requests that wait for a person. */
  readonly waiting: (count: number) => void;
}

export type StartPane = (host: HTMLElement, context: PaneContext) => PaneClient;

/** The window: one or two of the open projects; the sidebar of each switches between them. */
export class Workbench {
  private readonly doc: Document;
  private readonly layout: WorkbenchLayout;
  private readonly link: ControlLink;
  private readonly actions: CardActions;
  /** The project list of the start screen. */
  private recent: ProjectSwitcher | null = null;
  private readonly notes: HTMLElement;
  /** Says each change of the connection once, without moving the focus. */
  private readonly connection: HTMLElement;
  private connectionState: "connecting" | "connected" | "lost" | "restored" = "connecting";
  private readonly offline: HTMLElement;
  private readonly area: HTMLElement;
  private readonly welcome: HTMLElement;
  private readonly welcomeState: HTMLElement;
  private readonly panes = new Map<string, ProjectPane>();
  private readonly waiting = new Map<string, number>();
  /** Open projects of the last list: one that leaves it was closed. */
  private known = new Map<string, ProjectEntry>();
  /** Projects this window closes itself; they need no message. */
  private readonly closing = new Set<string>();
  /** Whether the pane area is too narrow for two projects; the pair is kept meanwhile. */
  private narrow = false;
  private readonly sizes: ResizeObserver | null;
  /** The top bar: brand, the active project, the connection and the settings. */
  private readonly barProject: HTMLElement;
  private readonly barState: HTMLElement;
  private readonly appSettings: AppSettingsDialog;
  private readonly stopPrefs: () => void;
  private readonly clock: ReturnType<typeof setInterval>;

  constructor(
    root: HTMLElement, load: () => Promise<PageData>, private readonly startPane: StartPane,
  ) {
    const doc = root.ownerDocument;
    this.doc = doc;
    this.layout = new WorkbenchLayout(storage());
    this.link = new ControlLink(load, () => { this.update(); });
    this.actions = {
      select: (id) => { this.select(id); this.panes.get(id)?.card.focus(); },
      move: (id, before) => { this.layout.move(id, before); this.render(); },
      toggleSide: () => { this.layout.toggleSide(); this.render(); },
      run: (action) => { this.run(action); },
      list: async () => { await this.link.refresh(); return this.link.projects; },
      open: (path) => this.open(path),
      keepOpen: (project) => this.keepOpen(project),
      close: (project) => this.close(project),
      forget: async (path) => { await this.link.call("project.forget", { root: path }); },
    };
    this.notes = this.el("div", "workbench-notes");
    this.notes.setAttribute("role", "status");
    this.connection = this.el("p", "sr-only");
    this.connection.setAttribute("role", "status");
    this.connection.dataset.role = "workbench-connection";
    this.connection.dataset.state = this.connectionState;
    this.connection.textContent = CONNECTION_TEXT.connecting;
    this.offline = this.el("p", "workbench-note");
    this.offline.textContent = "Нет связи с AConsole. Соединение восстанавливается…";
    this.offline.hidden = true;
    this.area = this.el("main", "workbench-panes");
    this.welcome = this.el("div", "workbench-welcome");
    this.welcome.hidden = true;
    this.welcomeState = this.el("div", "client-connection");
    this.welcomeState.dataset.role = "connection";
    const shell = this.el("div", "workbench");
    const bar = this.el("header", "app-bar");
    const brand = this.el("span", "app-bar-brand");
    brand.textContent = "AConsole";
    this.barProject = this.el("span", "app-bar-project");
    this.barState = this.el("span", "app-bar-state");
    this.barState.dataset.state = "connecting";
    this.barState.textContent = "Подключение";
    const gear = this.button("app-bar-settings", "⚙", () => { this.openSettings(); });
    gear.title = "Настройки";
    gear.setAttribute("aria-label", "Настройки");
    bar.append(brand, this.barProject, this.barState, gear);
    shell.append(bar, this.connection, this.offline, this.notes, this.welcome, this.area);
    root.replaceChildren(shell);
    this.appSettings = new AppSettingsDialog(doc, shell);
    this.stopPrefs = watchUiPrefs((prefs) => { applyUiPrefs(doc.documentElement, prefs); });
    // The settings of one project offer the others: the chosen one opens in its own pane.
    shell.addEventListener("aconsole:settings-project", (event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (typeof detail !== "object" || detail === null) return;
      const { project, section } = detail as { project?: unknown; section?: unknown };
      if (typeof project !== "string" || !this.known.has(project)) return;
      this.select(project);
      this.openSettings(typeof section === "string" ? section : undefined);
    });
    // Until the first measurement the window is the best guess for the area.
    this.narrow = (doc.defaultView?.innerWidth ?? PAIR_MIN_WIDTH) < PAIR_MIN_WIDTH;
    // The area, not the window: it is what the two panes share.
    this.sizes = typeof ResizeObserver === "function"
      ? new ResizeObserver(() => { this.measure(); }) : null;
    this.sizes?.observe(this.area);
    this.clock = setInterval(() => { this.tick(); }, 1000);
  }

  connect(): Promise<void> {
    return this.link.connect();
  }

  dispose(): void {
    this.stopPrefs();
    this.sizes?.disconnect();
    clearInterval(this.clock);
    this.link.dispose();
    this.recent?.dispose();
    for (const pane of this.panes.values()) pane.dispose();
  }

  /** Follow the daemon: drop closed projects, replace the ones that were opened anew. */
  private update(): void {
    this.offline.hidden = this.link.ready || this.link.page === null;
    this.sayConnection();
    if (this.link.page !== null && (this.link.ready || this.link.projects.length > 0)) {
      const open = this.link.projects.filter(isOpen);
      const ids = open.map((project) => project.project_id);
      const epochs = new Map(open.map((project) => [project.project_id, project.epoch]));
      for (const [id, pane] of this.panes) {
        if (epochs.get(id) === pane.epoch) continue;
        pane.dispose();
        this.panes.delete(id);
        this.waiting.delete(id);
      }
      for (const [id, project] of this.known) {
        if (!ids.includes(id) && !this.closing.delete(id)) this.sayClosed(project);
      }
      this.known = new Map(open.map((project) => [project.project_id, project]));
      this.layout.reconcile(ids, this.link.page.projectId);
      for (const pane of this.panes.values()) pane.card.menu.render(this.link.projects);
      this.recent?.render(this.link.projects);
    }
    this.render();
  }

  private sayConnection(): void {
    const was = this.connectionState;
    const next = this.link.ready
      ? was === "lost" ? "restored" : was === "restored" ? "restored" : "connected"
      : was === "connecting" ? "connecting" : "lost";
    if (next === was) return;
    this.connectionState = next;
    this.connection.dataset.state = next;
    this.connection.textContent = CONNECTION_TEXT[next];
  }

  private measure(): void {
    // A hidden area (the start screen) measures 0 and changes nothing.
    const width = this.area.clientWidth;
    if (width === 0) return;
    const narrow = width < PAIR_MIN_WIDTH;
    if (narrow === this.narrow) return;
    this.narrow = narrow;
    this.area.dataset.narrow = String(narrow);
    this.render();
  }

  private render(): void {
    const page = this.link.page;
    const open = this.layout.order.flatMap((id) => this.known.get(id) ?? []);
    const shown = open.length === 0 ? [] : this.layout.shown(this.narrow);
    for (const id of shown) {
      const project = this.known.get(id);
      if (project === undefined || page === null || this.panes.has(id)) continue;
      const pane = new ProjectPane(this.doc, project, (host) => this.startPane(host, {
        page, project, layout: this.layout,
        waiting: (count) => { this.waiting.set(id, count); this.render(); },
      }), this.actions, () => { if (this.layout.active !== id) this.select(id); }, () => { this.leave(id); });
      this.panes.set(id, pane);
      this.area.append(pane.element);
    }
    for (const [id, pane] of this.panes) {
      const project = this.known.get(id);
      const place = shown.indexOf(id);
      pane.show(place === -1 ? null : place, shown.length > 1, id === this.layout.active,
        project === undefined ? "" : labelOf(project, open), project?.state === "warning");
      pane.card.render({
        projects: open, visible: shown, waiting: this.waiting, side: this.layout.pair !== null,
      });
    }
    const active = this.known.get(this.layout.active ?? "");
    this.doc.title = active === undefined ? "AConsole" : `${active.name} · AConsole`;
    this.barProject.textContent = active === undefined ? "" : labelOf(active, open);
    this.barProject.title = active?.root ?? "";
    this.barState.dataset.state = this.link.ready ? "ready" : "connecting";
    this.barState.textContent = this.link.ready ? "На связи" : "Подключение";
    this.renderWelcome(open.length === 0 && page !== null);
  }

  private renderWelcome(visible: boolean): void {
    this.area.hidden = visible;
    this.welcomeState.dataset.state = this.link.ready ? "ready" : "connecting";
    this.welcomeState.textContent = this.link.ready ? "Готово" : "Подключение";
    if (visible === !this.welcome.hidden) return;
    this.welcome.hidden = !visible;
    this.recent?.dispose();
    this.recent = null;
    this.welcome.replaceChildren();
    if (!visible) return;
    showSetupForm(this.welcome, {
      title: "Открыть проект",
      instruction: "Укажите абсолютный путь к существующей папке на этом компьютере " +
        "или выберите недавний проект ниже.",
      fields: [{ label: "Папка проекта", placeholder: "/home/user/projects/my-project" }],
      button: "Открыть проект",
      submit: async ([path = ""]) => {
        try {
          await this.open(path);
        } catch (cause) {
          throw new Error(explain(cause, this.link.projects));
        }
      },
    });
    const recent = this.el("div", "workbench-recent");
    const pick = this.button("", "Недавние проекты", () => { this.recent?.toggle(); });
    this.recent = new ProjectSwitcher(this.doc, pick, this.actions);
    recent.append(pick, this.recent.element);
    this.welcome.append(recent, this.welcomeState);
  }

  /** The gear of the top bar: the active project's settings, or Appearance in an empty window. */
  private openSettings(section?: string): void {
    const id = this.layout.active ?? "";
    const pane = this.panes.get(id);
    if (pane === undefined || !this.known.has(id)) {
      this.appSettings.open();
      return;
    }
    const open = this.layout.order.flatMap((item) => this.known.get(item) ?? []);
    pane.openSettings(section, open.map((project) => ({ id: project.project_id, label: labelOf(project, open) })));
  }

  private select(id: string): void {
    this.layout.activate(id);
    this.render();
  }

  /** Show the other project of the pair alone. */
  private leave(id: string): void {
    const other = this.layout.pair?.find((item) => item !== id);
    this.layout.toggleSide();
    if (other !== undefined) this.layout.activate(other);
    this.render();
  }

  private async open(root: string): Promise<void> {
    const reply = await this.link.call("workspace.open", { root }) as { project_id?: unknown };
    await this.link.refresh();
    if (typeof reply.project_id === "string" && this.known.has(reply.project_id)) {
      this.select(reply.project_id);
    }
  }

  private async keepOpen(project: ProjectEntry): Promise<void> {
    await this.link.call("project.keepOpen", { project_id: project.project_id, epoch: project.epoch });
    await this.link.refresh();
  }

  private async close(project: ProjectEntry): Promise<void> {
    await this.link.refresh();
    const now = this.link.projects.find((item) => item.project_id === project.project_id);
    if (now === undefined || now.epoch !== project.epoch || !isOpen(now)) return;
    if (now.busy && !(await this.confirmClose(now))) return;
    this.closing.add(now.project_id);
    try {
      await this.link.call("project.close", { project_id: now.project_id, epoch: now.epoch });
    } catch (cause) {
      this.closing.delete(now.project_id);
      throw cause;
    }
    await this.link.refresh();
  }

  private confirmClose(project: ProjectEntry): Promise<boolean> {
    const dialog = this.el("dialog", "workbench-confirm");
    const text = this.el("p");
    text.textContent = `В проекте «${project.name}» работают агенты или идут задачи. ` +
      "При закрытии они остановятся, для всех окон AConsole.";
    const no = this.button("", "Отмена", () => { dialog.close("no"); });
    const yes = this.button("workbench-danger", "Закрыть проект", () => { dialog.close("yes"); });
    const actions = this.el("div", "workbench-confirm-actions");
    actions.append(no, yes);
    dialog.append(text, actions);
    dialog.setAttribute("aria-label", "Закрыть проект?");
    this.doc.body.append(dialog);
    dialog.showModal();
    no.focus();
    return new Promise((resolve) => {
      dialog.addEventListener("close", () => {
        dialog.remove();
        resolve(dialog.returnValue === "yes");
      });
    });
  }

  private sayClosed(project: ProjectEntry): void {
    const note = this.note(`Проект «${project.name}» закрыт. Данные сохранены.`);
    note.append(this.button("project-keep", "Открыть снова", () => {
      note.remove();
      this.run(() => this.open(project.root));
    }));
  }

  private run(action: () => Promise<void>): void {
    void action().catch((cause: unknown) => { this.note(explain(cause, this.link.projects)); });
  }

  private note(text: string): HTMLElement {
    const note = this.el("p", "workbench-note");
    const message = this.el("span");
    message.textContent = text;
    const hide = this.button("workbench-note-hide", "×", () => { note.remove(); });
    hide.setAttribute("aria-label", "Скрыть сообщение");
    note.append(message, hide);
    this.notes.append(note);
    return note;
  }

  private tick(): void {
    this.doc.querySelectorAll<HTMLElement>("[data-closes-at]").forEach((item) => {
      item.textContent = `закроется через ${remaining(Number(item.dataset.closesAt))}`;
    });
  }

  private button(className: string, text: string, act: () => void): HTMLButtonElement {
    const button = this.el("button", className);
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", act);
    return button;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className = ""): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    if (className) node.className = className;
    return node;
  }
}

function storage(): Storage | null {
  try {
    return sessionStorage;
  } catch {
    return null;
  }
}
