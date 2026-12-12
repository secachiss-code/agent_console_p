/** One project known to the daemon, as `project.list` returns it. */
export interface ProjectEntry {
  readonly project_id: string;
  readonly name: string;
  readonly root: string;
  readonly current: boolean;
  readonly exists: boolean;
}

export interface ProjectActions {
  list(): Promise<readonly ProjectEntry[]>;
  open(root: string): Promise<void>;
  forget(root: string): Promise<void>;
}

export function readProjects(raw: unknown): readonly ProjectEntry[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((row: unknown) => {
    if (typeof row !== "object" || row === null) return [];
    const r = row as Record<string, unknown>;
    return typeof r["project_id"] === "string" && typeof r["root"] === "string"
      ? [{
          project_id: r["project_id"],
          name: typeof r["name"] === "string" ? r["name"] : r["root"],
          root: r["root"],
          current: r["current"] === true,
          exists: r["exists"] !== false,
        }]
      : [];
  });
}

/** A drop-down under the project row: recent projects and "open another folder". */
export class ProjectSwitcher {
  readonly element: HTMLElement;
  private readonly list: HTMLElement;
  private readonly error: HTMLElement;
  private readonly input: HTMLInputElement;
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
    this.element.setAttribute("aria-label", "Switch project");
    const head = doc.createElement("div");
    head.className = "project-menu-head";
    head.textContent = "Projects";
    this.list = doc.createElement("ul");
    this.list.className = "project-menu-list";
    const form = doc.createElement("form");
    form.className = "project-menu-open";
    this.input = doc.createElement("input");
    this.input.placeholder = "/absolute/path/to/project";
    this.input.autocomplete = "off";
    this.input.setAttribute("aria-label", "Path to open");
    const submit = doc.createElement("button");
    submit.type = "submit";
    submit.textContent = "Open";
    form.append(this.input, submit);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const root = this.input.value.trim();
      if (root) this.run(() => this.actions.open(root));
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
    else void this.open();
  }

  async open(): Promise<void> {
    this.element.hidden = false;
    this.anchor.setAttribute("aria-expanded", "true");
    this.error.textContent = "";
    this.doc.addEventListener("mousedown", this.onDocument);
    this.doc.addEventListener("keydown", this.onKey);
    this.list.replaceChildren(this.note("Loading…"));
    try {
      this.render(await this.actions.list());
    } catch (cause) {
      this.list.replaceChildren(this.note(message(cause)));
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

  private render(projects: readonly ProjectEntry[]): void {
    if (projects.length === 0) {
      this.list.replaceChildren(this.note("No projects yet"));
      this.input.focus();
      return;
    }
    this.list.replaceChildren(...projects.map((project) => {
      const item = this.doc.createElement("li");
      item.className = "project-menu-item";
      item.dataset.current = String(project.current);
      item.dataset.missing = String(!project.exists);
      const pick = this.doc.createElement("button");
      pick.type = "button";
      pick.className = "project-menu-pick";
      pick.title = project.root;
      const name = this.doc.createElement("strong");
      name.textContent = project.name;
      const path = this.doc.createElement("span");
      path.textContent = project.exists ? project.root : `${project.root} (missing)`;
      pick.append(name, path);
      pick.disabled = !project.exists;
      pick.addEventListener("click", () => {
        if (project.current) this.close();
        else this.run(() => this.actions.open(project.root));
      });
      item.append(pick);
      if (!project.current) {
        const forget = this.doc.createElement("button");
        forget.type = "button";
        forget.className = "project-menu-forget";
        forget.title = "Remove from this list (files stay on disk)";
        forget.setAttribute("aria-label", `Remove ${project.name} from the list`);
        forget.textContent = "×";
        forget.addEventListener("click", () => {
          this.run(async () => {
            await this.actions.forget(project.root);
            this.render(await this.actions.list());
          });
        });
        item.append(forget);
      }
      return item;
    }));
  }

  private run(action: () => Promise<void>): void {
    this.error.textContent = "";
    this.element.setAttribute("aria-busy", "true");
    void action().catch((cause: unknown) => {
      this.error.textContent = message(cause);
    }).finally(() => { this.element.removeAttribute("aria-busy"); });
  }

  private note(text: string): HTMLElement {
    const item = this.doc.createElement("li");
    item.className = "project-menu-note";
    item.textContent = text;
    return item;
  }
}

function message(cause: unknown): string {
  if (cause instanceof Error && cause.message) return cause.message;
  if (typeof cause === "object" && cause !== null && "message" in cause &&
    typeof cause.message === "string") return cause.message;
  return String(cause);
}
