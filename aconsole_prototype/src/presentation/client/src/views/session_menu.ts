/** Commands the session menu can run; each rejects with a readable error. */
export interface SessionActions {
  start(sessionId: string, profile: string): void;
  rename(sessionId: string, title: string): Promise<void>;
  stop(sessionId: string): Promise<void>;
  archive(sessionId: string): Promise<void>;
  restore(sessionId: string): Promise<void>;
  remove(sessionId: string): Promise<void>;
}

export interface SessionMenuTarget {
  readonly sessionId: string;
  readonly title: string;
  readonly archived: boolean;
  readonly running: boolean;
  /** The row the menu belongs to; rename edits its title in place. */
  readonly item: HTMLElement;
  readonly anchor: HTMLElement;
  /** Where the pointer was for a right click; the menu hangs under the anchor without it. */
  readonly point?: { readonly x: number; readonly y: number };
}

/** One shared pop-up menu for the "⋯" button and the right click of every session row. */
export class SessionMenu {
  readonly element: HTMLElement;
  private target: SessionMenuTarget | null = null;
  /** True while a row title is being edited; the sidebar defers re-rendering. */
  renaming = false;
  private readonly onDocument = (event: Event): void => {
    const node = event.target as Node | null;
    if (node !== null && !this.element.contains(node) && !this.target?.anchor.contains(node)) {
      this.close();
    }
  };
  private readonly onKey = (event: KeyboardEvent): void => {
    if (event.key === "Escape") this.close();
  };

  constructor(
    private readonly doc: Document,
    private readonly actions: SessionActions,
    private readonly profiles: readonly string[],
    private readonly report: (message: string) => void,
    private readonly renameEnded: () => void = () => {},
  ) {
    this.element = doc.createElement("div");
    this.element.className = "session-menu";
    this.element.setAttribute("role", "menu");
    this.element.hidden = true;
  }

  get openFor(): string | null {
    return this.target?.sessionId ?? null;
  }

  open(target: SessionMenuTarget): void {
    const again = this.target?.sessionId === target.sessionId && !this.element.hidden;
    this.close();
    if (again && target.point === undefined) return;
    this.target = target;
    const items: HTMLElement[] = [];
    if (target.running) {
      items.push(this.item("Stop agent", () => this.run(() => this.actions.stop(target.sessionId))));
    } else if (!target.archived) {
      for (const profile of this.profiles) {
        items.push(this.item(`Start ${profile}`, () => {
          this.close();
          this.actions.start(target.sessionId, profile);
        }));
      }
    }
    const rename = this.item("Rename", () => { this.close(); this.rename(target); });
    if (items.length > 0) rename.classList.add("session-menu-split");
    items.push(rename);
    items.push(target.archived
      ? this.item("Restore", () => this.run(() => this.actions.restore(target.sessionId)))
      : this.item("Archive", () => this.run(() => this.actions.archive(target.sessionId))));
    const remove = this.item("Delete…", () => {
      if (remove.dataset.confirm !== "true") {
        remove.dataset.confirm = "true";
        remove.textContent = "Delete for good?";
        return;
      }
      this.run(() => this.actions.remove(target.sessionId));
    });
    remove.classList.add("session-menu-danger");
    items.push(remove);
    this.element.replaceChildren(...items);
    this.element.hidden = false;
    target.anchor.setAttribute("aria-expanded", "true");
    const box = target.anchor.getBoundingClientRect();
    const { offsetWidth: width, offsetHeight: height } = this.element;
    const { clientWidth, clientHeight } = this.doc.documentElement;
    const left = target.point?.x ?? box.right - width;
    const top = target.point?.y ?? box.bottom + 4;
    this.element.style.left = `${Math.round(Math.max(8, Math.min(left, clientWidth - width - 8)))}px`;
    this.element.style.top = `${Math.round(Math.max(8, Math.min(top, clientHeight - height - 8)))}px`;
    this.doc.addEventListener("mousedown", this.onDocument);
    this.doc.addEventListener("keydown", this.onKey);
    items[0]?.focus();
  }

  close(): void {
    this.target?.anchor.setAttribute("aria-expanded", "false");
    this.target = null;
    this.element.hidden = true;
    this.doc.removeEventListener("mousedown", this.onDocument);
    this.doc.removeEventListener("keydown", this.onKey);
  }

  dispose(): void {
    this.close();
    this.element.remove();
  }

  /** Swap the row title for an input; Enter saves, Escape or blur cancels. */
  rename(target: SessionMenuTarget): void {
    const input = this.doc.createElement("input");
    input.className = "client-session-rename";
    input.value = target.title;
    input.maxLength = 120;
    input.setAttribute("aria-label", "Session title");
    target.item.dataset.renaming = "true";
    this.renaming = true;
    target.item.prepend(input);
    let done = false;
    const finish = (save: boolean): void => {
      if (done) return;
      done = true;
      const title = input.value.trim();
      input.remove();
      delete target.item.dataset.renaming;
      this.renaming = false;
      this.renameEnded();
      if (save && title && title !== target.title) {
        void this.actions.rename(target.sessionId, title).catch((cause: unknown) => {
          this.report(message(cause));
        });
      }
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); finish(true); }
      if (event.key === "Escape") { event.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", () => { finish(true); });
    input.focus();
    input.select();
  }

  private run(action: () => Promise<void>): void {
    this.close();
    void action().catch((cause: unknown) => { this.report(message(cause)); });
  }

  private item(label: string, onClick: () => void): HTMLButtonElement {
    const button = this.doc.createElement("button");
    button.type = "button";
    button.className = "session-menu-item";
    button.setAttribute("role", "menuitem");
    button.textContent = label;
    button.addEventListener("click", onClick);
    return button;
  }
}

function message(cause: unknown): string {
  if (cause instanceof Error && cause.message) return cause.message;
  if (typeof cause === "object" && cause !== null && "message" in cause &&
    typeof cause.message === "string") return cause.message;
  return String(cause);
}
