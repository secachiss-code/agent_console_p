import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { afterPress, gateKey } from "../src/ui/press_gate";

class FakeDocument {
  private readonly listeners = new Map<string, () => void>();
  addEventListener(type: string, listener: () => void): void { this.listeners.set(type, listener); }
  fire(type: string): void { this.listeners.get(type)?.(); }
}

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

test("a redraw waits for the press to end, and only the latest one runs", () => {
  const doc = new FakeDocument();
  const ran: string[] = [];
  const key = gateKey("view");
  afterPress(doc as unknown as Document, key, () => ran.push("now"));
  expect(ran).toEqual(["now"]);
  doc.fire("pointerdown");
  afterPress(doc as unknown as Document, key, () => ran.push("old"));
  afterPress(doc as unknown as Document, key, () => ran.push("new"));
  afterPress(doc as unknown as Document, gateKey("other"), () => ran.push("other"));
  expect(ran).toEqual(["now"]);
  doc.fire("pointerup");
  expect(ran).toEqual(["now"]);  // The click is delivered first.
  vi.runAllTimers();
  expect(ran).toEqual(["now", "new", "other"]);
});
