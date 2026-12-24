/**
 * Reloads the page when the daemon serves a newer build.
 *
 * A long-lived or cached tab keeps the old script after ``scripts/build.sh`` and a
 * daemon restart; it would then talk to the new daemon with old screens. The
 * script this page runs is compared with the one the daemon's ``index.html`` names
 * now: at start, on focus and every half minute.
 */
const SCRIPT = /<script[^>]*type="module"[^>]*src="([^"]+)"/;

export class BuildWatch {
  constructor(private readonly win: Window, private readonly everyMs = 30_000) {}

  start(): void {
    void this.check();
    this.win.setInterval(() => { void this.check(); }, this.everyMs);
    this.win.addEventListener("focus", () => { void this.check(); });
  }

  /** The script of this page, as its ``index.html`` named it. */
  private running(): string | null {
    const script = this.win.document.querySelector<HTMLScriptElement>('script[type="module"][src]');
    return script === null ? null : new URL(script.src, this.win.location.href).pathname;
  }

  private async check(): Promise<void> {
    const mine = this.running();
    if (mine === null || !mine.includes("/assets/")) return;
    let served: string | undefined;
    try {
      const response = await this.win.fetch("/", { cache: "no-store" });
      if (!response.ok) return;
      served = SCRIPT.exec(await response.text())?.[1];
    } catch {
      return;
    }
    if (served === undefined) return;
    if (new URL(served, this.win.location.href).pathname !== mine) this.win.location.reload();
  }
}
