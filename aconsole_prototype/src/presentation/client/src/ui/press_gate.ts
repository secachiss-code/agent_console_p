/**
 * Redraws wait while a mouse button or a finger is down.
 *
 * A view that replaces its buttons while one is pressed takes the click away:
 * the press lands on the old button and the release on the new one. Live
 * views pass their DOM changes through ``afterPress``; a change asked for
 * during a press runs once the click has been delivered. Only the latest
 * change of each key runs.
 */
class PressGate {
  private held = false;
  private readonly waiting = new Map<string, () => void>();

  constructor(doc: Document) {
    doc.addEventListener("pointerdown", () => { this.held = true; }, true);
    const release = (): void => {
      // The click comes right after pointerup: let it reach the button first.
      setTimeout(() => {
        this.held = false;
        const runs = [...this.waiting.values()];
        this.waiting.clear();
        for (const run of runs) run();
      }, 0);
    };
    doc.addEventListener("pointerup", release, true);
    doc.addEventListener("pointercancel", release, true);
  }

  run(key: string, change: () => void): void {
    if (this.held) this.waiting.set(key, change);
    else change();
  }
}

const gates = new WeakMap<Document, PressGate>();

export function afterPress(doc: Document, key: string, change: () => void): void {
  let gate = gates.get(doc);
  if (gate === undefined) {
    gate = new PressGate(doc);
    gates.set(doc, gate);
  }
  gate.run(key, change);
}

let made = 0;

/** A key of its own for one view instance. */
export function gateKey(name: string): string {
  made += 1;
  return `${name}:${made}`;
}
