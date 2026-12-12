import { describe, expect, it } from "vitest";

import {
  compact, sumUsage, usageBuckets, worked, type UsageReport, type UsageRow,
} from "../../src/views/usage_report_view";

const row = (day: string, output: number, owner = "s"): UsageRow => ({
  day, owner, agent: "claude", model: "m", requests: 1, fresh: 1, cache_write: 10, output,
  cache_read: 1000,
});
const report = (rows: UsageRow[]): UsageReport =>
  ({ rows, names: {}, owner: "session", today: "2026-03-01" });

describe("usage report", () => {
  it("puts each day into its day, month and year", () => {
    const rows = [row("2025-12-31", 1), row("2026-01-31", 2), row("2026-02-28", 3), row("2026-03-01", 4)];
    const days = usageBuckets(report(rows), "day");
    expect(days).toHaveLength(30);
    expect(days.slice(-2).map((item) => [item.key, item.output])).toEqual([
      ["2026-02-28", 3], ["2026-03-01", 4]]);
    expect(days[0]?.key).toBe("2026-01-31");
    const months = usageBuckets(report(rows), "month");
    expect([months[0]?.key, months.at(-1)?.key]).toEqual(["2025-04", "2026-03"]);
    expect(months.slice(-4).map((item) => item.output)).toEqual([1, 2, 3, 4]);
    const years = usageBuckets(report(rows), "year");
    expect(years.slice(-2).map((item) => [item.key, item.output])).toEqual([["2025", 1], ["2026", 9]]);
  });

  it("keeps cache reads out of the new tokens", () => {
    const total = sumUsage("x", [row("2026-03-01", 4), row("2026-03-01", 5)]);
    expect(worked(total)).toBe(31);
    expect(total.cache_read).toBe(2000);
  });

  it("shortens large numbers", () => {
    expect([compact(950), compact(1500), compact(2_400_000)]).toEqual(["950", "1,5 тыс", "2,4 млн"]);
  });
});
