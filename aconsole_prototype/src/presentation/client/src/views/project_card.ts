import { labelOf, remaining, type ProjectEntry } from "../store/project_list";
import { ProjectSwitcher, type ProjectActions } from "./project_switcher";
import { iconButton, type IconName } from "../ui/icons";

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

/** Keep project order independent of the length of the current session list. */
export class ProjectCard {
  readonly menu: ProjectSwitcher;
  private readonly others: HTMLElement[] = [];
  private readonly state: HTMLElement;
  private readonly list: HTMLElement;
  private readonly current: HTMLElement;
  private readonly count: HTMLElement;
  private readonly side: HTMLButtonElement;
  private shown = "";

  constructor(
    private readonly doc: Document, private readonly id: string,
    private readonly slots: ProjectSlots, private readonly actions: CardActions,
  ) {
    const tools = this.el("div", "project-tools");
    const title = this.el("span", "project-heading");
    title.textContent = "Проекты";
    this.count = this.el("span", "project-count");
    const add = this.icon("folder", "Открыть проект", "project-open", "add", () => { this.menu.toggle(); });
    this.side = this.icon("side", "Рядом", "project-side", "side", () => { actions.toggleSide(); });
    tools.append(title, this.count, this.side, add);

    this.menu = new ProjectSwitcher(doc, add, actions, id);
    this.list = this.el("div", "project-list");
    this.list.setAttribute("role", "group");
    this.list.setAttribute("aria-label", "Открытые проекты");
    this.current = this.el("div", "project-current");
    this.state = this.el("div", "project-own-state");
    this.current.append(slots.row, this.state);
    this.list.append(this.current);
    slots.section.before(tools, this.menu.element, this.list);
    slots.pick.disabled = false;
    slots.pick.setAttribute("aria-current", "true");
    slots.pick.setAttribute("aria-haspopup", "dialog");
    slots.pick.addEventListener("click", () => { this.menu.toggle(); });
    this.sortable(this.current, slots.row, id);
    this.list.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      const rows = Array.from(this.list.querySelectorAll<HTMLButtonElement>(".project-switch"));
      const index = rows.findIndex((button) => button === event.target);
      if (index < 0) return;
      event.preventDefault();
      rows[index + (event.key === "ArrowDown" ? 1 : -1)]?.focus();
    });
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
    this.count.textContent = String(projects.length);
    projects.forEach((project, at) => {
      if (at === own) return;
      const row = this.other(project, view);
      this.others.push(row);
      if (at < own) this.current.before(row);
      else this.list.append(row);
    });
    this.renderOwn(projects[own], projects);
    this.side.hidden = projects.length < 2;
    this.side.setAttribute("aria-pressed", String(side));
    this.side.title = side ? "Показать один проект" : "Показать два проекта рядом";
    this.side.setAttribute("aria-label", this.side.title);
    if (key) {
      this.slots.section.parentElement
        ?.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
    }
  }

  focus(): void {
    this.menu.close();
    this.slots.pick.focus({ preventScroll: true });
    this.current.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  dispose(): void {
    this.menu.dispose();
  }

  private renderOwn(project: ProjectEntry | undefined, all: readonly ProjectEntry[]): void {
    this.slots.row.querySelector(".project-close")?.remove();
    if (project !== undefined) {
      this.slots.pick.setAttribute("aria-label", `Текущий проект ${labelOf(project, all)}. Список проектов`);
      this.slots.row.append(this.closer(project, labelOf(project, all)));
    }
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
    const text = this.el("span", "project-text");
    const path = this.el("span", "client-project-path");
    // Keep the leading slash at the left when the parent path is ellipsized.
    path.textContent = `\u200e${project.root.slice(0, project.root.lastIndexOf("/")) || "/"}\u200e`;
    text.append(name, path);
    pick.append(icon, text);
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
    const close = this.icon("close", `Закрыть проект ${label}`, "project-close", `${project.project_id}:close`, () => {
      this.actions.run(() => this.actions.close(project));
    });
    close.title = `Закрыть проект ${label}`;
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
    handle.addEventListener("dragstart", (event) => { event.dataTransfer?.setData(DRAGGED, id); });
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

  private icon(name: IconName, label: string, className: string, key: string, act: () => void): HTMLButtonElement {
    const button = iconButton(this.doc, name, label, className);
    button.dataset["key"] = key;
    button.addEventListener("click", act);
    return button;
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
