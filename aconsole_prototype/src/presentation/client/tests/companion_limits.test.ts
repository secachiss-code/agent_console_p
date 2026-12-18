import { describe, expect, it } from "vitest";
import { limitRows, merge, open, tightest, type LimitRow } from "../companion/limits";

const row = (used: number | null, updatedAt: number | null): LimitRow => ({
  profile: "claude", status: used === null ? "waiting" : "ready", updatedAt,
  windows: used === null ? [] : [{ label: "5h", used, resetsAt: 2_000_000_000 }],
});

describe("companion limits", () => {
  it("keeps known windows when a page only waits", () => {
    const kept = merge({}, [row(40, 100)], 1000);
    const next = merge(kept, [row(null, null)], 2000);
    expect(next["claude"]?.windows[0]?.used).toBe(40);
    expect(next["claude"]?.seenAt).toBe(2000);
  });

  it("takes newer windows and ignores older ones", () => {
    const kept = merge({}, [row(40, 100)], 1000);
    expect(merge(kept, [row(60, 200)], 2000)["claude"]?.windows[0]?.used).toBe(60);
    expect(merge(kept, [row(10, 50)], 2000)["claude"]?.windows[0]?.used).toBe(40);
  });

  it("drops passed windows and rejects malformed rows", () => {
    const passed: LimitRow = { ...row(99, 1), windows: [{ label: "5h", used: 99, resetsAt: 1 }] };
    expect(open(passed, Date.now())).toEqual([]);
    expect(tightest([passed, row(30, 1)], Date.now())).toBe(30);
    expect(limitRows([{ profile: "x" }])).toBeNull();
    expect(limitRows([row(5, 1)])).toHaveLength(1);
  });
});
