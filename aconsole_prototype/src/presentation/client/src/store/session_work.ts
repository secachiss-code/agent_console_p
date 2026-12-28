/** Browser-side choices, scoped to the daemon project and the server session. */
export type WorkMode = "code" | "docs";

export const MODE_NAMES = { code: "Код", docs: "Документация" } as const;

export function sessionKey(project: string, session: string, field: string): string {
  return `aconsole.session.${JSON.stringify([project, session])}.${field}`;
}

export class SessionWork {
  private readonly modes = new Map<string, WorkMode>();
  private readonly last = new Map<WorkMode, string>();
  private readonly panels = new Map<string, string>();
  selected: WorkMode = "code";

  constructor(private readonly project: string) {}

  mode(id: string): WorkMode {
    const known = this.modes.get(id);
    if (known) return known;
    let mode: WorkMode = "code";
    try {
      if (localStorage.getItem(sessionKey(this.project, id, "mode")) === "docs") mode = "docs";
    } catch { /* Browser storage is optional. */ }
    this.modes.set(id, mode);
    return mode;
  }

  assign(id: string, mode: WorkMode): void {
    this.modes.set(id, mode);
    try {
      localStorage.setItem(sessionKey(this.project, id, "mode"), mode);
    } catch { /* Keep the choice for this pane. */ }
  }

  enter(id: string): void {
    this.selected = this.mode(id);
    this.last.set(this.selected, id);
  }

  previous(): string | undefined {
    return this.last.get(this.selected);
  }

  remember(id: string, panel: string): void {
    this.panels.set(id, panel);
    try {
      sessionStorage.setItem(sessionKey(this.project, id, "panel"), panel);
    } catch { /* The in-memory selection still works. */ }
  }

  panel(id: string): string | null {
    try {
      return this.panels.get(id) ?? sessionStorage.getItem(sessionKey(this.project, id, "panel"));
    } catch {
      return this.panels.get(id) ?? null;
    }
  }

  remove(id: string): void {
    this.modes.delete(id);
    this.panels.delete(id);
    try {
      localStorage.removeItem(sessionKey(this.project, id, "mode"));
      localStorage.removeItem(sessionKey(this.project, id, "document"));
      sessionStorage.removeItem(sessionKey(this.project, id, "panel"));
    } catch { /* Storage may be blocked. */ }
  }
}
