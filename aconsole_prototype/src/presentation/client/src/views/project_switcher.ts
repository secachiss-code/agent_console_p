import {
  explain, isOpen, labelOf, remaining, type ProjectEntry,
} from "../store/project_list";

export interface ProjectActions {
  list(): Promise<readonly ProjectEntry[]>;
  /** Open the folder, or go to the project when it is open. */
  open(root: string): Promise<void>;
  keepOpen(project: ProjectEntry): Promise<void>;
  close(project: ProjectEntry): Promise<void>;
  forget(root: string): Promise<void>;
}

const STATE_TEXT: Readonly<Record<string, string>> = {
  opening: "открывается…", open: "открыт", closing: "закрывается…",
};

/** A drop-down with the known projects, their real state and "open another folder". */
export class ProjectSwitcher {
  readonly element: HTMLElement;
  private readonly list: HTMLElement;
  private readonly error: HTMLElement;
  private readonly input: HTMLInputElement;
  private projects: readonly ProjectEntry[] = [];
  private readonly onDocument = (event: Event): void => {
    const target = event.target as Node | null;
    if (target !== null && !this.element.contains(target) && !this.anchor.contains(target)) {
      this.close();
    }
  };
  private readonly onKey = (event: KeyboardEvent): void => {
    if (event.key === "Escape") this.close();
  };

  constructor(
    private readonly doc: Document,
    private readonly anchor: HTMLElement,
    private readonly actions: ProjectActions,
  ) {
    this.element = doc.createElement("div");
    this.element.className = "project-menu";
    this.element.hidden = true;
    this.element.setAttribute("role", "dialog");
    this.element.setAttribute("aria-label", "Проекты");
    const head = doc.createElement("div");
    head.className = "project-menu-head";
    head.textContent = "Проекты";
    this.list = doc.createElement("ul");
    this.list.className = "project-menu-list";
    const form = doc.createElement("form");
    form.className = "project-menu-open";
    this.input = doc.createElement("input");
    this.input.placeholder = "/путь/к/папке/проекта";
    this.input.autocomplete = "off";
    this.input.setAttribute("aria-label", "Папка проекта");
    const submit = doc.createElement("button");
    submit.type = "submit";
    submit.textContent = "Открыть";
    form.append(this.input, submit);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const root = this.input.value.trim();
      if (root) this.open(root);
    });
    this.error = doc.createElement("p");
    this.error.className = "project-menu-error";
    this.error.setAttribute("role", "alert");
    this.element.append(head, this.list, form, this.error);
    anchor.setAttribute("aria-haspopup", "dialog");
    anchor.setAttribute("aria-expanded", "false");
  }

  get isOpen(): boolean {
    return !this.element.hidden;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else void this.show();
  }

  async show(): Promise<void> {
    this.element.hidden = false;
    this.anchor.setAttribute("aria-expanded", "true");
    this.error.textContent = "";
    this.doc.addEventListener("mousedown", this.onDocument);
    this.doc.addEventListener("keydown", this.onKey);
    this.list.replaceChildren(this.note("Загрузка…"));
    try {
      this.render(await this.actions.list());
      if (this.projects.length === 0) this.input.focus();
    } catch (cause) {
      this.list.replaceChildren(this.note(explain(cause, [])));
    }
  }

  close(): void {
    this.element.hidden = true;
    this.anchor.setAttribute("aria-expanded", "false");
    this.doc.removeEventListener("mousedown", this.onDocument);
    this.doc.removeEventListener("keydown", this.onKey);
  }

  dispose(): void {
    this.close();
    this.element.remove();
  }

  /** Show a newer list while the menu is open. */
  render(projects: readonly ProjectEntry[]): void {
    if (!this.isOpen) return;
    this.projects = projects;
    this.list.replaceChildren(...(projects.length === 0 ? [this.note("Проектов пока нет")]
      : projects.map((project) => this.item(project))));
  }

  private item(project: ProjectEntry): HTMLElement {
    const label = labelOf(project, this.projects);
    const item = this.doc.createElement("li");
    item.className = "project-menu-item";
    item.dataset.project = project.project_id;
    item.dataset.state = project.state;
    const pick = this.doc.createElement("button");
    pick.type = "button";
    pick.className = "project-menu-pick";
    pick.title = project.root;
    const name = this.doc.createElement("strong");
    name.textContent = label;
    const path = this.doc.createElement("span");
    // The path is clipped from the left (rtl); the LRM keeps its slashes in place.
    path.textContent = `\u200e${project.exists ? project.root : `${project.root} (папки нет)`}\u200e`;
    pick.append(name, path);
    const state = this.state(project);
    if (state !== null) pick.append(state);
    pick.disabled = !project.exists && !isOpen(project) || project.state === "closing";
    pick.addEventListener("click", () => { this.open(project.root); });
    item.append(pick);
    if (project.state === "warning") {
      item.append(this.action("project-keep", "Оставить открытым",
        `Оставить открытым ${label}`, () => this.actions.keepOpen(project)));
    }
    if (isOpen(project)) {
      item.append(this.action("project-menu-forget", "×", `Закрыть проект ${label}`,
        () => this.actions.close(project)));
    } else if (project.state === "closed") {
      item.append(this.action("project-menu-forget", "×",
        `Убрать ${label} из списка (файлы останутся на диске)`,
        () => this.actions.forget(project.root)));
    }
    return item;
  }

  private state(project: ProjectEntry): HTMLElement | null {
    const line = this.doc.createElement("em");
    if (project.state === "warning" && project.closes_at_ms !== null) {
      line.dataset.closesAt = String(project.closes_at_ms);
      line.textContent = `закроется через ${remaining(project.closes_at_ms)}`;
      return line;
    }
    const text = STATE_TEXT[project.state];
    if (text === undefined) return null;
    line.textContent = project.busy ? `${text} · идёт работа` : text;
    return line;
  }

  private action(
    className: string, text: string, label: string, act: () => Promise<void>,
  ): HTMLButtonElement {
    const button = this.doc.createElement("button");
    button.type = "button";
    button.className = className;
    button.textContent = text;
    button.title = label;
    button.setAttribute("aria-label", label);
    button.addEventListener("click", () => {
      this.run(async () => {
        await act();
        this.render(await this.actions.list());
      });
    });
    return button;
  }

  private open(root: string): void {
    this.run(async () => {
      await this.actions.open(root);
      this.input.value = "";
      this.close();
    });
  }

  private run(action: () => Promise<void>): void {
    this.error.textContent = "";
    this.element.setAttribute("aria-busy", "true");
    void action().catch(async (cause: unknown) => {
      try {
        this.render(await this.actions.list());
      } catch { /* the first error says more */ }
      this.error.textContent = explain(cause, this.projects);
    }).finally(() => { this.element.removeAttribute("aria-busy"); });
  }

  private note(text: string): HTMLElement {
    const item = this.doc.createElement("li");
    item.className = "project-menu-note";
    item.textContent = text;
    return item;
  }
}
