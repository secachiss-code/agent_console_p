import {
  explain, isOpen, labelOf, remaining, type ProjectEntry,
} from "../store/project_list";
import { WorkbenchLayout } from "../store/workbench_layout";
import { ControlLink, type PageData } from "../transport/control_link";
import { ProjectPane, type PaneClient } from "./project_pane";
import { ProjectSwitcher } from "./project_switcher";
import { ProjectTabs } from "./project_tabs";
import { showSetupForm } from "./workspace_setup_view";

const NARROW = "(max-width: 900px)";

/** What the shell gives to the client of one project. */
export interface PaneContext {
  readonly page: PageData;
  readonly project: ProjectEntry;
  readonly layout: WorkbenchLayout;
  /** The number of permission requests that wait for a person. */
  readonly waiting: (count: number) => void;
}

export type StartPane = (host: HTMLElement, context: PaneContext) => PaneClient;

/** The window: tabs of the open projects and one or two of them on the screen. */
export class Workbench {
  private readonly doc: Document;
  private readonly layout: WorkbenchLayout;
  private readonly link: ControlLink;
  private readonly tabs: ProjectTabs;
  private readonly menu: ProjectSwitcher;
  private readonly side: HTMLButtonElement;
  private readonly notes: HTMLElement;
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
  private readonly narrow: MediaQueryList;
  private readonly clock: ReturnType<typeof setInterval>;

  constructor(
    root: HTMLElement, load: () => Promise<PageData>, private readonly startPane: StartPane,
  ) {
    const doc = root.ownerDocument;
    this.doc = doc;
    this.layout = new WorkbenchLayout(storage());
    this.link = new ControlLink(load, () => { this.update(); });
    this.tabs = new ProjectTabs(doc, {
      select: (id) => { this.select(id); },
      move: (id, before) => { this.layout.move(id, before); this.render(); },
      keepOpen: (project) => { this.run(() => this.keepOpen(project)); },
      close: (project) => { this.run(() => this.close(project)); },
    });
    const bar = this.el("header", "workbench-bar");
    const add = this.button("workbench-add", "+", () => { this.menu.toggle(); });
    add.title = "Открыть проект";
    add.setAttribute("aria-label", "Открыть проект");
    this.side = this.button("workbench-side", "Рядом", () => {
      this.layout.toggleSide();
      this.render();
    });
    this.menu = new ProjectSwitcher(doc, add, {
      list: async () => { await this.link.refresh(); return this.link.projects; },
      open: (path) => this.open(path),
      keepOpen: (project) => this.keepOpen(project),
      close: (project) => this.close(project),
      forget: async (path) => { await this.link.call("project.forget", { root: path }); },
    });
    const adding = this.el("div", "workbench-adding");
    adding.append(add, this.menu.element);
    bar.append(this.tabs.element, adding, this.side);
    this.notes = this.el("div", "workbench-notes");
    this.notes.setAttribute("role", "status");
    this.offline = this.el("p", "workbench-note");
    this.offline.textContent = "Нет связи с AConsole. Соединение восстанавливается…";
    this.offline.hidden = true;
    this.area = this.el("main", "workbench-panes");
    this.welcome = this.el("div", "workbench-welcome");
    this.welcome.hidden = true;
    this.welcomeState = this.el("div", "client-connection");
    this.welcomeState.dataset.role = "connection";
    const shell = this.el("div", "workbench");
    shell.append(bar, this.offline, this.notes, this.welcome, this.area);
    root.replaceChildren(shell);
    this.narrow = matchMedia(NARROW);
    this.narrow.addEventListener("change", () => { this.render(); });
    this.clock = setInterval(() => { this.tick(); }, 1000);
  }

  connect(): Promise<void> {
    return this.link.connect();
  }

  dispose(): void {
    clearInterval(this.clock);
    this.link.dispose();
    this.menu.dispose();
    for (const pane of this.panes.values()) pane.dispose();
  }

  /** Follow the daemon: drop closed projects, replace the ones that were opened anew. */
  private update(): void {
    this.offline.hidden = this.link.ready || this.link.page === null;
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
      this.menu.render(this.link.projects);
    }
    this.render();
  }

  private render(): void {
    const page = this.link.page;
    const open = this.layout.order.flatMap((id) => this.known.get(id) ?? []);
    const shown = open.length === 0 ? [] : this.layout.shown(this.narrow.matches);
    for (const id of shown) {
      const project = this.known.get(id);
      if (project === undefined || page === null || this.panes.has(id)) continue;
      const pane = new ProjectPane(this.doc, project, (host) => this.startPane(host, {
        page, project, layout: this.layout,
        waiting: (count) => { this.waiting.set(id, count); this.render(); },
      }), () => { if (this.layout.active !== id) this.select(id); }, () => { this.leave(id); });
      this.panes.set(id, pane);
      this.area.append(pane.element);
    }
    for (const [id, pane] of this.panes) {
      const project = this.known.get(id);
      const place = shown.indexOf(id);
      pane.show(place === -1 ? null : place, shown.length > 1, id === this.layout.active,
        project === undefined ? "" : labelOf(project, open), project?.state === "warning");
    }
    this.tabs.render(open, this.layout.active, shown, this.waiting);
    this.side.disabled = open.length < 2;
    this.side.setAttribute("aria-pressed", String(this.layout.pair !== null));
    this.side.title = open.length < 2 ? "Откройте второй проект, чтобы показать два рядом"
      : this.layout.pair === null ? "Показать два проекта рядом"
        : this.narrow.matches ? "Окно узкое: пара сохранена, показан один проект" : "Показать один проект";
    const active = this.known.get(this.layout.active ?? "");
    this.doc.title = active === undefined ? "AConsole" : `${active.name} · AConsole`;
    this.renderWelcome(open.length === 0 && page !== null);
  }

  private renderWelcome(visible: boolean): void {
    this.area.hidden = visible;
    this.welcomeState.dataset.state = this.link.ready ? "ready" : "connecting";
    this.welcomeState.textContent = this.link.ready ? "Ready" : "Connecting";
    if (visible === !this.welcome.hidden) return;
    this.welcome.hidden = !visible;
    this.welcome.replaceChildren();
    if (!visible) return;
    showSetupForm(this.welcome, {
      title: "Open a project",
      instruction: "Enter the absolute path to an existing folder on this machine, " +
        "or choose a recent one with “+”.",
      fields: [{ label: "Project folder", placeholder: "/home/user/projects/my-project" }],
      button: "Open project",
      submit: async ([path = ""]) => {
        try {
          await this.open(path);
        } catch (cause) {
          throw new Error(explain(cause, this.link.projects));
        }
      },
    });
    this.welcome.append(this.welcomeState);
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
