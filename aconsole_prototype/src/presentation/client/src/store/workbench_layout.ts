/** What a project showed when it was last on the screen. */
export interface Place {
  readonly session: string | null;
  readonly panel: string | null;
}

type Pair = readonly [string, string];
type Store = Pick<Storage, "getItem" | "setItem">;

const KEY = "aconsole.layout";

/**
 * The layout of one browser window: tab order, the selected project and the
 * pair shown side by side. It lives in the window's sessionStorage and never
 * opens a project by itself: closed projects simply leave it.
 */
export class WorkbenchLayout {
  order: string[] = [];
  active: string | null = null;
  pair: Pair | null = null;
  private recent: string[] = [];
  private places: Record<string, Place> = {};

  constructor(private readonly store: Store | null) {
    try {
      const raw = JSON.parse(store?.getItem(KEY) ?? "null") as Record<string, unknown> | null;
      if (raw === null) return;
      this.order = texts(raw["order"]);
      this.active = typeof raw["active"] === "string" ? raw["active"] : null;
      const pair = texts(raw["pair"]);
      if (pair[0] !== undefined && pair[1] !== undefined) this.pair = [pair[0], pair[1]];
      if (typeof raw["places"] === "object" && raw["places"] !== null) {
        this.places = raw["places"] as Record<string, Place>;
      }
    } catch { /* a damaged layout is no layout */ }
  }

  /** Follow the projects that are really open. ``preferred`` is the daemon's choice. */
  reconcile(open: readonly string[], preferred: string | null = null): void {
    this.order = [...this.order.filter((id) => open.includes(id)),
      ...open.filter((id) => !this.order.includes(id))];
    this.recent = this.recent.filter((id) => open.includes(id));
    const left = this.pair?.filter((id) => open.includes(id)) ?? [];
    if (left.length < 2) this.pair = null;
    if (this.active === null || !open.includes(this.active)) {
      this.active = left[0] ?? this.recent[0] ??
        (preferred !== null && open.includes(preferred) ? preferred : this.order[0] ?? null);
    }
    this.save();
  }

  /** Select a project. Side by side, a third project takes the place of the selected one. */
  activate(id: string): void {
    if (this.pair !== null && !this.pair.includes(id)) {
      this.pair = this.pair[0] === this.active ? [id, this.pair[1]] : [this.pair[0], id];
    }
    this.recent = [id, ...this.recent.filter((other) => other !== id)];
    this.active = id;
    this.save();
  }

  /** Show the selected project next to the one used before it, or alone again. */
  toggleSide(): void {
    if (this.pair !== null) {
      this.pair = null;
    } else if (this.active !== null) {
      const other = this.recent.find((id) => id !== this.active) ??
        this.order.find((id) => id !== this.active);
      if (other !== undefined) this.pair = [this.active, other];
    }
    this.save();
  }

  /** Keep this pane and choose its neighbour explicitly. */
  showBeside(id: string): void {
    if (this.active === null || id === this.active || !this.order.includes(id)) return;
    this.pair = this.pair?.[1] === this.active ? [id, this.active] : [this.active, id];
    this.save();
  }

  /** Put a tab in front of another one. */
  move(id: string, before: string): void {
    if (id === before || !this.order.includes(id)) return;
    const rest = this.order.filter((other) => other !== id);
    const from = this.order.indexOf(id);
    const to = this.order.indexOf(before);
    rest.splice(rest.indexOf(before) + (from < to ? 1 : 0), 0, id);
    this.order = rest;
    this.save();
  }

  /** The projects on the screen. A narrow one shows the selected and keeps the pair. */
  shown(narrow: boolean): readonly string[] {
    if (this.pair !== null && !narrow) return this.pair;
    return this.active === null ? [] : [this.active];
  }

  place(id: string): Place | null {
    return this.places[id] ?? null;
  }

  remember(id: string, place: Place): void {
    this.places = { ...this.places, [id]: place };
    this.save();
  }

  private save(): void {
    try {
      this.store?.setItem(KEY, JSON.stringify({
        order: this.order, active: this.active, pair: this.pair, places: this.places,
      }));
    } catch { /* private mode */ }
  }
}

function texts(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string") : [];
}
