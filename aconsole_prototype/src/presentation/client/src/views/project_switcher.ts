import { iconButton } from "../ui/icons";
import {
  explain, isOpen, labelOf, remaining, type ProjectEntry,
} from "../store/project_list";

export interface ProjectActions {
  select(id: string): void;
  beside(id: string): void;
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
  private readonly notice: HTMLElement;
  private readonly input: HTMLInputElement;
  private readonly submit: HTMLButtonElement;
  private projects: readonly ProjectEntry[] = [];
  private readonly onDocument = (event: Event): void => {
    const target = event.target as Node | null;
    if (target !== null && !this.element.contains(target) && !this.anchor.contains(target)) {
      this.close();
    }
  };
  private readonly onKey = (event: KeyboardEvent): void => {
    if (event.key === "Escape") {
      this.close();
      this.anchor.focus();
    }
  };

  constructor(
    private readonly doc: Document,
    private readonly anchor: HTMLElement,
    private readonly actions: ProjectActions,
    private readonly current?: string,
  ) {
    this.element = doc.createElement("div");
    this.element.className = "project-menu";
    this.element.hidden = true;
    this.element.setAttribute("role", "dialog");
    this.element.setAttribute("aria-label", "Проекты");
    const head = doc.createElement("div");
    head.className = "project-menu-head";
    head.textContent = "Выбор проекта";
    const back = iconButton(doc, "close", "Закрыть список проектов", "project-menu-back");
    back.addEventListener("click", () => { this.close(); this.anchor.focus(); });
    head.append(back);
    this.list = doc.createElement("ul");
    this.list.className = "project-menu-list";
    const form = doc.createElement("form");
    form.className = "project-menu-open";
    this.input = doc.createElement("input");
    this.input.placeholder = "Имя или /путь";
    this.input.autocomplete = "off";
    this.input.setAttribute("aria-label", "Папка проекта");
    this.input.addEventListener("input", () => {
      this.error.textContent = "";
      this.notice.textContent = "";
      this.filter();
    });
    this.submit = doc.createElement("button");
    this.submit.type = "submit";
    this.submit.textContent = "Открыть";
    form.append(this.input, this.submit);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const root = this.input.value.trim();
      const first = this.list.querySelector<HTMLButtonElement>(".project-menu-pick:enabled");
      if (root.startsWith("/")) this.open(root);
      else if (root && first) first.click();
      else this.error.textContent = "Укажите полный путь к папке, начиная с /";
    });
    this.error = doc.createElement("p");
    this.error.className = "project-menu-error";
    this.error.setAttribute("role", "alert");
    this.notice = doc.createElement("p");
    this.notice.className = "project-menu-notice";
    this.notice.setAttribute("role", "status");
    const appearance = doc.createElement("button");
    appearance.type = "button";
    appearance.className = "settings-link";
    appearance.textContent = "Внешний вид…";
    appearance.addEventListener("click", () => {
      this.close();
      this.anchor.focus();
      this.anchor.dispatchEvent(new CustomEvent("aconsole:settings", { detail: "appearance", bubbles: true }));
    });
    this.element.append(head, form, this.error, this.notice, this.list, appearance);
    this.element.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const picks = Array.from(this.list.querySelectorAll<HTMLButtonElement>(".project-menu-pick:enabled"));
      const at = picks.findIndex((pick) => pick === event.target);
      if (event.target !== this.input && at < 0) return;
      event.preventDefault();
      const next = event.key === "ArrowDown" ? at + 1 : at < 0 ? picks.length - 1 : at - 1;
      (picks[next] ?? this.input).focus();
    });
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
    this.notice.textContent = "";
    this.doc.addEventListener("mousedown", this.onDocument);
    this.doc.addEventListener("keydown", this.onKey);
    this.projects = [];
    this.submit.disabled = !this.input.value.trim().startsWith("/");
    this.input.focus();
    this.input.select();
    this.list.replaceChildren(this.note("Загрузка…"));
    try {
      this.render(await this.actions.list());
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
    const focused = this.doc.activeElement;
    const row = focused?.closest<HTMLElement>(".project-menu-item");
    const id = row && this.list.contains(row) ? row.dataset["project"] : undefined;

    this.projects = projects;
    this.filter();
    if (id && focused) {
      const updated = this.list.querySelector<HTMLElement>(`[data-project="${CSS.escape(id)}"]`);
      const button = Array.from(updated?.children ?? []).find((child) => child.className === focused.className);
      if (button instanceof HTMLButtonElement && !button.disabled) button.focus();
      else this.input.focus();
    }
  }

  private filter(): void {
    const query = this.input.value.trim().toLowerCase();
    const rows: HTMLElement[] = [];
    const matches = this.projects.filter((project) =>
      project.name.toLowerCase().includes(query) || project.root.toLowerCase().includes(query));
    for (const open of [true, false]) {
      const group = matches.filter((project) => isOpen(project) === open);
      if (group.length === 0) continue;
      rows.push(this.note(open ? "Открытые" : "Недавние"), ...group.map((project) => this.item(project)));
    }
    if (!rows.length) rows.push(this.note(query ? "Совпадений нет" : "Проектов пока нет"));
    this.list.replaceChildren(...rows);
    const found = this.list.querySelector(".project-menu-pick:enabled");
    this.submit.disabled = !query || (!query.startsWith("/") && !found);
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
    const fullPath = project.root;
    path.dir = "ltr";
    path.textContent = fullPath.length > 48 ? `${fullPath.slice(0, 18)}…${fullPath.slice(-28)}` : fullPath;
    if (!project.exists) path.append(" (папки нет)");
    pick.setAttribute("aria-description", fullPath);
    pick.append(name, path);
    const state = this.state(project);
    if (state !== null) pick.append(state);
    pick.disabled = !project.exists && !isOpen(project) || project.state === "closing";
    if (project.project_id === this.current) pick.setAttribute("aria-current", "true");
    pick.addEventListener("click", () => {
      if (!isOpen(project)) return this.open(project.root);
      this.close();
      this.actions.select(project.project_id);
    });
    item.append(pick);
    const copy = this.doc.createElement("button");
    copy.type = "button";
    copy.className = "project-copy";
    copy.textContent = "⧉";
    copy.title = "Копировать путь";
    copy.setAttribute("aria-label", `Копировать путь проекта ${label}`);
    copy.addEventListener("click", async () => {
      try {
        await this.doc.defaultView!.navigator.clipboard.writeText(fullPath);
        this.error.textContent = "";
        this.notice.textContent = "Путь скопирован";
      } catch {
        this.notice.textContent = "";
        this.error.textContent = `Скопируйте путь вручную: ${fullPath}`;
      }
    });
    item.append(copy);
    if (project.state === "warning") {
      item.append(this.action("project-keep", "Оставить открытым",
        `Оставить открытым ${label}`, () => this.actions.keepOpen(project)));
    }
    if (isOpen(project)) {
      if (this.current && project.project_id !== this.current) {
        const side = iconButton(this.doc, "side", `Показать рядом: ${label}`, "project-menu-side");
        side.addEventListener("click", () => {
          this.close();
          this.actions.beside(project.project_id);
          this.anchor.focus();
        });
        item.append(side);
      }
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
    const text = project.project_id === this.current ? "текущий" : STATE_TEXT[project.state];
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
    if (this.element.hasAttribute("aria-busy")) return;
    this.error.textContent = "";
    this.notice.textContent = "";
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
