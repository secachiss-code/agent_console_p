import type { ProjectEntry } from "../store/project_list";
import { ProjectCard, type CardActions, type ProjectSlots } from "./project_card";

const TOUCH_MS = 20_000;

/** What runs inside a pane: the client of one project. */
export interface PaneClient {
  readonly slots: ProjectSlots;
  dispose(): void;
  touch(): void;
}

/**
 * The place of one open project on the screen. It stays in the page while the
 * project is hidden, so its terminal and panels are there when it returns.
 */
export class ProjectPane {
  readonly element: HTMLElement;
  readonly epoch: string;
  /** The open projects in the sidebar of this one. */
  readonly card: ProjectCard;
  private readonly head: HTMLElement;
  private readonly name: HTMLElement;
  private readonly client: PaneClient;
  private readonly body: HTMLElement;
  private readonly observer: ResizeObserver;
  private touched = 0;
  private warned = false;

  constructor(
    doc: Document, project: ProjectEntry, start: (host: HTMLElement) => PaneClient,
    actions: CardActions, selected: () => void, alone: () => void,
  ) {
    this.epoch = project.epoch ?? "";
    this.element = doc.createElement("section");
    this.element.className = "project-pane";
    this.element.dataset.project = project.project_id;
    this.element.hidden = true;
    this.head = doc.createElement("header");
    this.head.className = "project-pane-head";
    this.name = doc.createElement("strong");
    const path = doc.createElement("span");
    path.textContent = project.root;
    const leave = doc.createElement("button");
    leave.type = "button";
    leave.textContent = "×";
    leave.title = "Убрать из «Рядом», проект останется открытым";
    leave.setAttribute("aria-label", `${leave.title}: ${project.name}`);
    leave.addEventListener("click", (event) => { event.stopPropagation(); alone(); });
    this.head.append(this.name, path, leave);
    const body = doc.createElement("div");
    body.className = "project-pane-body";
    this.body = body;
    this.element.append(this.head, body);
    for (const kind of ["pointerdown", "keydown", "wheel"]) {
      this.element.addEventListener(kind, () => { this.touch(); }, { capture: true, passive: true });
    }
    this.head.addEventListener("click", selected);
    body.addEventListener("focusin", selected);
    body.addEventListener("pointerdown", selected);
    this.observer = new ResizeObserver(([entry]) => {
      const width = entry?.contentRect.width ?? 0;
      if (width > 0) this.element.dataset.width = width <= 560 ? "narrow" : width <= 760 ? "compact" : "wide";
    });
    this.observer.observe(this.element);
    this.client = start(body);
    this.card = new ProjectCard(doc, project.project_id, this.client.slots, actions);
  }

  /** ``place`` is the position on the screen, or ``null`` for a hidden project. */
  show(place: number | null, split: boolean, active: boolean, label: string, warned: boolean): void {
    this.element.hidden = place === null;
    this.element.style.order = String(place ?? 0);
    this.element.dataset.active = String(active);
    this.element.setAttribute("aria-label", `Проект ${label}`);
    this.head.hidden = !split;
    this.name.textContent = label;
    this.warned = warned;
  }

  /** The settings of this project; ``projects`` are the open projects the dialog may switch to. */
  openSettings(section: string | undefined, projects: readonly { id: string; label: string }[]): void {
    this.body.dispatchEvent(new CustomEvent("aconsole:settings", { detail: { section, projects } }));
  }

  dispose(): void {
    this.observer.disconnect();
    this.card.dispose();
    this.client.dispose();
    this.element.remove();
  }

  /** A person acts in this project. The daemon hears it now and then, or at once when it warns. */
  private touch(): void {
    const now = Date.now();
    if (now - this.touched < (this.warned ? 1000 : TOUCH_MS)) return;
    this.touched = now;
    this.client.touch();
  }
}
