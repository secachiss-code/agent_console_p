export interface SessionRow {
  readonly sessionId: string;
  readonly title: string;
}

export class SessionStore {
  private rows: readonly SessionRow[] = [];

  replace(rows: readonly SessionRow[]): void {
    this.rows = rows;
  }

  list(): readonly SessionRow[] {
    return this.rows;
  }
}
