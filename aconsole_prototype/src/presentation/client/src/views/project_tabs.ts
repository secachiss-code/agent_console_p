import { labelOf, remaining, type ProjectEntry } from "../store/project_list";

export interface TabActions {
  select(id: string): void;
  move(id: string, before: string): void;
  keepOpen(project: ProjectEntry): void;
  close(project: ProjectEntry): void;
}

/** The tabs of the open projects. */
export class ProjectTabs {
  readonly element: HTMLElement;
  private shown = "";

  constructor(private readonly doc: Document, private readonly actions: TabActions) {
    this.element = doc.createElement("div");
    this.element.className = "project-tabs";
    this.element.setAttribute("role", "tablist");
    this.element.setAttribute("aria-label", "Открытые проекты");
  }

  /** ``visible`` are the projects on the screen, ``waiting`` counts permission requests. */
  render(
    projects: readonly ProjectEntry[], active: string | null, visible: readonly string[],
    waiting: ReadonlyMap<string, number>,
  ): void {
    const state = JSON.stringify([projects, active, visible, [...waiting]]);
    if (state === this.shown) return;
    this.shown = state;
    const focused = this.doc.activeElement;
    const key = focused instanceof HTMLElement && this.element.contains(focused)
      ? focused.dataset.key : undefined;
    this.element.replaceChildren(...projects.map((project) =>
      this.tab(project, projects, active, visible, waiting.get(project.project_id) ?? 0)));
    if (key) this.element.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus();
  }

  private tab(
    project: ProjectEntry, all: readonly ProjectEntry[], active: string | null,
    visible: readonly string[], waiting: number,
  ): HTMLElement {
    const id = project.project_id;
    const label = labelOf(project, all);
    const tab = this.doc.createElement("div");
    tab.className = "project-tab";
    tab.dataset.project = id;
    tab.dataset.state = project.state;
    tab.dataset.active = String(id === active);
    tab.dataset.visible = String(visible.includes(id));
    tab.dataset.busy = String(project.busy);
    tab.draggable = true;
    tab.addEventListener("dragstart", (event) => {
      event.dataTransfer?.setData("text/aconsole-project", id);
    });
    tab.addEventListener("dragover", (event) => {
      if (event.dataTransfer?.types.includes("text/aconsole-project")) event.preventDefault();
    });
    tab.addEventListener("drop", (event) => {
      const moved = event.dataTransfer?.getData("text/aconsole-project");
      if (moved) this.actions.move(moved, id);
    });
    const pick = this.button("project-tab-pick", label, `${id}:pick`, () => { this.actions.select(id); });
    pick.setAttribute("role", "tab");
    pick.setAttribute("aria-selected", String(id === active));
    pick.title = project.busy ? `${project.root} · идёт работа` : project.root;
    if (waiting > 0) {
      const mark = this.doc.createElement("span");
      mark.className = "project-tab-waiting";
      mark.textContent = String(waiting);
      mark.title = `Ждёт разрешения: ${waiting}`;
      mark.setAttribute("aria-label", mark.title);
      pick.append(mark);
    }
    tab.append(pick);
    if (project.state === "warning" && project.closes_at_ms !== null) {
      const time = this.doc.createElement("span");
      time.className = "project-tab-time";
      time.dataset.closesAt = String(project.closes_at_ms);
      time.textContent = `закроется через ${remaining(project.closes_at_ms)}`;
      tab.append(time, this.button("project-keep", "Оставить открытым", `${id}:keep`,
        () => { this.actions.keepOpen(project); }));
    }
    const close = this.button("project-tab-close", "×", `${id}:close`,
      () => { this.actions.close(project); });
    close.title = "Закрыть проект";
    close.setAttribute("aria-label", `Закрыть проект ${label}`);
    tab.append(close);
    return tab;
  }

  private button(className: string, text: string, key: string, act: () => void): HTMLButtonElement {
    const button = this.doc.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = text;
    button.dataset.key = key;
    button.addEventListener("click", act);
    return button;
  }
}
