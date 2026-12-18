import { labelOf, remaining, type ProjectEntry } from "../store/project_list";
import { ProjectSwitcher, type ProjectActions } from "./project_switcher";
import { ActionTray, attachSegmentThumb } from "../ui/glass";

const DRAGGED = "text/aconsole-project";

/** The places in the sidebar of one project that the window fills. */
export interface ProjectSlots {
  /** The project with its sessions. */
  readonly section: HTMLElement;
  /** Its head row, and the button in it that opens the project list. */
  readonly row: HTMLElement;
  readonly pick: HTMLButtonElement;
}

export interface CardActions extends ProjectActions {
  select(id: string): void;
  move(id: string, before: string): void;
  toggleSide(): void;
  /** Report a failure of an action started from the card. */
  run(action: () => Promise<void>): void;
}

export interface CardView {
  readonly projects: readonly ProjectEntry[];
  /** The projects on the screen. */
  readonly visible: readonly string[];
  /** Permission requests that wait for a person, by project. */
  readonly waiting: ReadonlyMap<string, number>;
  readonly side: boolean;
}

/**
 * The open projects in the sidebar of one of them: its own row stays in place
 * with the sessions under it, the others are rows above and below it.
 */
export class ProjectCard {
  readonly menu: ProjectSwitcher;
  private readonly others: HTMLElement[] = [];
  private readonly state: HTMLElement;
  private readonly foot: HTMLElement;
  private readonly side: HTMLButtonElement;
  private readonly single: HTMLButtonElement;
  private readonly layoutGroup: HTMLElement;
  /** The actions of the own project behind a glass handle; closing lives here. */
  private readonly tray: ActionTray;
  private readonly trayClose: HTMLButtonElement;
  private own: { project: ProjectEntry; label: string } | null = null;
  private trayPress = false;
  private shown = "";

  constructor(
    private readonly doc: Document, private readonly id: string,
    private readonly slots: ProjectSlots, private readonly actions: CardActions,
  ) {
    this.menu = new ProjectSwitcher(doc, slots.pick, actions);
    this.state = this.el("div", "project-own-state");
    slots.row.after(this.state, this.menu.element);
    slots.pick.disabled = false;
    slots.pick.addEventListener("click", () => { this.menu.toggle(); });
    this.sortable(slots.section, slots.row, id);
    this.foot = this.el("div", "project-foot");
    const add = this.button("project-open", "+ Открыть проект", "add", () => {
      void this.menu.show();
      this.menu.element.scrollIntoView({ block: "nearest" });
    });
    this.single = this.button("project-single", "Один", "single", () => {
      if (this.side.getAttribute("aria-pressed") === "true") actions.toggleSide();
    });
    this.side = this.button("project-side", "Рядом", "side", () => { actions.toggleSide(); });
    this.layoutGroup = this.el("div", "project-layout");
    this.layoutGroup.setAttribute("role", "group");
    this.layoutGroup.setAttribute("aria-label", "Проекты на экране");
    this.layoutGroup.append(this.single, this.side);
    attachSegmentThumb(this.layoutGroup);
    this.foot.append(add, this.layoutGroup);
    slots.section.after(this.foot);
    this.tray = new ActionTray(doc, "Действия проекта");
    this.tray.element.classList.add("project-tray");
    // The row is draggable to reorder projects; a drag of the handle opens the tray instead.
    this.tray.element.addEventListener("pointerdown", () => { this.trayPress = true; });
    doc.addEventListener("pointerup", () => { this.trayPress = false; });
    this.trayClose = this.tray.add("Закрыть проект", () => {
      const own = this.own;
      this.tray.toggle(false);
      if (own !== null) this.actions.run(() => this.actions.close(own.project));
    }, "project-close project-tray-close", `${id}:close`);
  }

  render(view: CardView): void {
    const { projects, visible, waiting, side } = view;
    const state = JSON.stringify([projects, visible, [...waiting], side]);
    if (state === this.shown) return;
    this.shown = state;
    const focused = this.doc.activeElement;
    const key = focused instanceof HTMLElement && this.slots.section.parentElement?.contains(focused)
      ? focused.dataset["key"] : undefined;
    for (const row of this.others.splice(0)) row.remove();
    const own = projects.findIndex((project) => project.project_id === this.id);
    projects.forEach((project, at) => {
      if (at === own) return;
      const row = this.other(project, view);
      this.others.push(row);
      // The own section never leaves the page: it keeps its scroll and focus.
      if (at < own) this.slots.section.before(row);
      else this.foot.before(row);
    });
    this.renderOwn(projects[own], projects);
    this.layoutGroup.hidden = projects.length < 2;
    this.side.setAttribute("aria-pressed", String(side));
    this.single.setAttribute("aria-pressed", String(!side));
    this.side.title = side ? "Показать один проект" : "Показать два проекта рядом";
    if (key) {
      this.slots.section.parentElement
        ?.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
    }
  }

  focus(): void {
    this.slots.pick.focus({ preventScroll: true });
  }

  dispose(): void {
    this.menu.dispose();
  }

  private renderOwn(project: ProjectEntry | undefined, all: readonly ProjectEntry[]): void {
    this.own = project === undefined ? null : { project, label: labelOf(project, all) };
    if (project === undefined) {
      this.tray.element.remove();
    } else {
      this.trayClose.setAttribute("aria-label", `Закрыть проект ${this.own?.label ?? ""}`);
      if (this.tray.element.parentElement !== this.slots.row) this.slots.row.append(this.tray.element);
    }
    this.slots.section.dataset.state = project?.state ?? "";
    this.slots.section.dataset.busy = String(project?.busy === true);
    const warning = project === undefined ? [] : this.warning(project);
    this.state.replaceChildren(...warning);
    this.state.hidden = warning.length === 0;
  }

  private other(project: ProjectEntry, view: CardView): HTMLElement {
    const id = project.project_id;
    const label = labelOf(project, view.projects);
    const item = this.el("div", "project-other");
    item.dataset["project"] = id;
    item.dataset["state"] = project.state;
    item.dataset["visible"] = String(view.visible.includes(id));
    item.dataset["busy"] = String(project.busy);
    const row = this.el("div", "project-row");
    const pick = this.button("project-switch", "", `${id}:pick`, () => { this.actions.select(id); });
    pick.title = project.busy ? `${project.root} · идёт работа` : project.root;
    pick.setAttribute("aria-label", `Перейти в проект ${label}`);
    const icon = this.el("span", "project-icon");
    icon.setAttribute("aria-hidden", "true");
    const name = this.el("strong", "project-name");
    name.textContent = label;
    pick.append(icon, name);
    const waiting = view.waiting.get(id) ?? 0;
    if (waiting > 0) {
      const mark = this.el("span", "project-waiting");
      mark.textContent = String(waiting);
      mark.title = `Ждёт разрешения: ${waiting}`;
      pick.setAttribute("aria-label", `Перейти в проект ${label}. ${mark.title}`);
      pick.append(mark);
    }
    row.append(pick, this.closer(project, label));
    item.append(row);
    const warning = this.warning(project);
    if (warning.length > 0) {
      const state = this.el("div", "project-own-state");
      state.append(...warning);
      item.append(state);
    }
    this.sortable(item, row, id);
    return item;
  }

  private closer(project: ProjectEntry, label: string): HTMLButtonElement {
    const close = this.button("project-close", "×", `${project.project_id}:close`, () => {
      this.actions.run(() => this.actions.close(project));
    });
    close.title = "Закрыть проект";
    close.setAttribute("aria-label", `Закрыть проект ${label}`);
    return close;
  }

  private warning(project: ProjectEntry): HTMLElement[] {
    if (project.state !== "warning" || project.closes_at_ms === null) return [];
    const time = this.el("span", "project-time");
    time.dataset["closesAt"] = String(project.closes_at_ms);
    time.textContent = `закроется через ${remaining(project.closes_at_ms)}`;
    return [time, this.button("project-keep", "Оставить открытым", `${project.project_id}:keep`,
      () => { this.actions.run(() => this.actions.keepOpen(project)); })];
  }

  /** Drag ``handle`` to change the order; ``target`` takes a dropped project. */
  private sortable(target: HTMLElement, handle: HTMLElement, id: string): void {
    handle.draggable = true;
    handle.addEventListener("dragstart", (event) => {
      if (this.trayPress) {
        event.preventDefault();
        return;
      }
      event.dataTransfer?.setData(DRAGGED, id);
    });
    target.addEventListener("dragover", (event) => {
      if (event.dataTransfer?.types.includes(DRAGGED)) event.preventDefault();
    });
    target.addEventListener("drop", (event) => {
      const moved = event.dataTransfer?.getData(DRAGGED);
      if (!moved) return;
      event.preventDefault();
      this.actions.move(moved, id);
    });
  }

  private button(className: string, text: string, key: string, act: () => void): HTMLButtonElement {
    const button = this.el("button", className);
    button.type = "button";
    button.textContent = text;
    button.dataset["key"] = key;
    button.addEventListener("click", act);
    return button;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K, className: string): HTMLElementTagNameMap[K] {
    const node = this.doc.createElement(tag);
    node.className = className;
    return node;
  }
}
