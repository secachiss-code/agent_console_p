/** Commands the session menu can run; each rejects with a readable error. */
export interface SessionActions {
  moveMode?(id: string): void;
  start(sessionId: string, profile: string): void;
  rename(sessionId: string, title: string): Promise<void>;
  stop(sessionId: string): Promise<void>;
  archive(sessionId: string): Promise<void>;
  restore(sessionId: string): Promise<void>;
  remove(sessionId: string): Promise<void>;
}

export interface SessionMenuTarget {
  readonly documentation?: boolean;
  readonly sessionId: string;
  readonly title: string;
  readonly archived: boolean;
  readonly running: boolean;
  /** A Web session: no CLI can be started in it. */
  readonly web?: boolean;
  /** The CLI profile of the running agent, if one runs. */
  readonly profile?: string;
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
  /** The session whose row may vanish after a command run from the menu. */
  private actedOn: string | null = null;
  private readonly onKey = (event: KeyboardEvent): void => {
    const items = this.items();
    const at = items.indexOf(this.doc.activeElement as HTMLButtonElement);
    const move = (index: number): void => {
      event.preventDefault();
      items[(index + items.length) % items.length]?.focus();
    };
    switch (event.key) {
      case "Escape": {
        event.preventDefault();
        const anchor = this.target?.anchor;
        this.close();
        anchor?.focus();
        return;
      }
      case "ArrowDown": move(at + 1); return;
      case "ArrowUp": move(at < 0 ? -1 : at - 1); return;
      case "Home": move(0); return;
      case "End": move(-1); return;
      case "Tab": {
        // Leave the menu as if from its button: the browser moves on from there.
        const anchor = this.target?.anchor;
        this.close();
        anchor?.focus();
        return;
      }
      default:
    }
  };

  /** CLI profiles busy with finding fixes: they cannot be started from the menu. */
  frozen: ReadonlySet<string> = new Set();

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

  /**
   * Open from the keyboard: Enter, Space and ArrowDown focus the first item,
   * ArrowUp the last. Handled here, not by the native click of the button, so
   * the key that opened the menu never reaches its items.
   */
  keyOpen(event: KeyboardEvent, target: SessionMenuTarget): void {
    if (!["Enter", " ", "ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    if (this.openFor !== target.sessionId) this.open(target);
    const items = this.items();
    (event.key === "ArrowUp" ? items[items.length - 1] : items[0])?.focus();
  }

  /** The session acted on since the last call; its row may be gone after the next render. */
  takeActedOn(): string | null {
    const id = this.actedOn;
    this.actedOn = null;
    return id;
  }

  open(target: SessionMenuTarget): void {
    const again = this.target?.sessionId === target.sessionId && !this.element.hidden;
    this.close();
    if (again && target.point === undefined) return;
    this.target = target;
    const items: HTMLElement[] = [];
    if (target.running) {
      const stop = this.item("Остановить агента", () => this.run(() => this.actions.stop(target.sessionId)));
      if (target.profile !== undefined && this.frozen.has(target.profile)) this.lock(stop, target.profile);
      items.push(stop);
    } else if (!target.archived && target.web !== true) {
      for (const profile of this.profiles) {
        const start = this.item(`Запустить ${profile}`, () => {
          this.leave();
          this.actions.start(target.sessionId, profile);
        });
        if (this.frozen.has(profile)) this.lock(start, profile);
        items.push(start);
      }
    }
    const rename = this.item("Переименовать", () => { this.close(); this.rename(target); });
    if (items.length > 0) rename.classList.add("session-menu-split");
    items.push(rename);
    if (this.actions.moveMode) {
      const destination = target.documentation ? "Код" : "Документация";
      items.push(this.item(`Перенести в «${destination}»`, () => {
        this.leave();
        this.actions.moveMode?.(target.sessionId);
      }));
    }
    items.push(target.archived
      ? this.item("Восстановить", () => this.run(() => this.actions.restore(target.sessionId)))
      : this.item("В архив", () => this.run(() => this.actions.archive(target.sessionId))));
    const remove = this.item("Удалить…", () => {
      if (remove.dataset.confirm !== "true") {
        remove.dataset.confirm = "true";
        remove.textContent = "Удалить навсегда?";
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
    input.setAttribute("aria-label", "Название сессии");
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

  /** Close after a command: the focus goes back to the button of the row. */
  private leave(): void {
    const anchor = this.target?.anchor;
    this.actedOn = this.target?.sessionId ?? null;
    this.close();
    anchor?.focus();
  }

  private run(action: () => Promise<void>): void {
    this.leave();
    void action().catch((cause: unknown) => { this.report(message(cause)); });
  }

  private items(): HTMLButtonElement[] {
    return Array.from(this.element.querySelectorAll<HTMLButtonElement>("[role=menuitem]"));
  }

  /** An action on a CLI busy with finding fixes: shown, but not available. */
  private lock(button: HTMLButtonElement, profile: string): void {
    button.disabled = true;
    button.setAttribute("aria-disabled", "true");
    button.title = `${profile} сейчас исправляет замечания проекта`;
    button.textContent = `${button.textContent ?? ""} — ${profile} занят исправлениями`;
  }

  private item(label: string, onClick: () => void): HTMLButtonElement {
    const button = this.doc.createElement("button");
    button.type = "button";
    button.className = "session-menu-item";
    button.setAttribute("role", "menuitem");
    button.tabIndex = -1;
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
