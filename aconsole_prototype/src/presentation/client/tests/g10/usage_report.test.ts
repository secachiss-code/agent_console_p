import { describe, expect, it } from "vitest";

import {
  activeFilters, compact, defaultPeriod, deliveryModes, groupName, intervalPeriod, lostData, NO_FILTERS,
  requests, sortRows, sourceCounts, today, toggleFilter, tokens,
  type UsageCounters, type UsageCoverage, type UsageInterval, type UsageReport,
} from "../../src/views/usage_report_model";
import { worked } from "../../src/views/usage_report_view";

const counters = (more: Partial<UsageCounters> = {}): UsageCounters => ({
  events: 2, requests: 2, fresh: 1, cache_write: 10, cache_read: 1000, output: 4, new: 15,
  full: 1015, cache_read_pct: 99, requests_incomplete: false, known: true, ...more,
});
const coverage = (state: UsageCoverage["state"] = "complete"): UsageCoverage => ({
  state, as_of_ms: 0, sources: [], missing_projects: [], requests_incomplete: false, notes: [],
});
const interval = (key: string, more: Partial<UsageCounters> = {}): UsageInterval =>
  ({ key, from_ms: 0, to_ms: 0, ...counters(more) });
const report = (summary: UsageCounters): UsageReport => ({
  scope: "project", tz: "UTC", bucket: "day",
  period: { from: "2026-01-01", to: "2026-01-31", from_ms: 0, to_ms: 0 },
  summary, series: [], breakdown: {}, names: {}, coverage: coverage(),
});

describe("usage report", () => {
  it("takes the last 30 days of the zone, today included, with an exclusive end", () => {
    expect(defaultPeriod("2026-03-01")).toEqual({ from: "2026-01-31", to: "2026-03-02" });
    // 23:30 UTC on Dec 31 is already Jan 1 in Moscow.
    const late = new Date(Date.UTC(2026, 11, 31, 23, 30));
    expect([today("UTC", late), today("Europe/Moscow", late)]).toEqual(["2026-12-31", "2027-01-01"]);
  });

  it("turns a chart interval into dates kept inside the period", () => {
    const period = { from: "2026-01-15", to: "2026-03-10" };
    expect(intervalPeriod("2026-02-03", "day", period)).toEqual({ from: "2026-02-03", to: "2026-02-04" });
    expect(intervalPeriod("2026-01", "month", period)).toEqual({ from: "2026-01-15", to: "2026-02-01" });
    expect(intervalPeriod("2026-12", "month", { from: "2026-01-01", to: "2028-01-01" }))
      .toEqual({ from: "2026-12-01", to: "2027-01-01" });
    expect(intervalPeriod("2026", "year", period)).toEqual({ from: "2026-01-15", to: "2026-03-10" });
  });

  it("adds and removes filters by id", () => {
    const one = toggleFilter(NO_FILTERS, "model", "opus");
    const two = toggleFilter(one, "session", "s1");
    expect(activeFilters(two)).toEqual([["model", "opus"], ["session", "s1"]]);
    expect(two.session_ids).toEqual(["s1"]);
    expect(activeFilters(toggleFilter(two, "model", "opus"))).toEqual([["session", "s1"]]);
  });

  it("sorts table rows by any column", () => {
    const rows = [interval("2026-01-02", { new: 5 }), interval("2026-01-01", { new: 9 }),
      interval("2026-01-03", { new: 1 })];
    expect(sortRows(rows, { column: "key", descending: true }).map((row) => row.key))
      .toEqual(["2026-01-03", "2026-01-02", "2026-01-01"]);
    expect(sortRows(rows, { column: "new", descending: true }).map((row) => row.new)).toEqual([9, 5, 1]);
    expect(sortRows(rows, { column: "new", descending: false }).map((row) => row.new)).toEqual([1, 5, 9]);
  });

  it("says how certain a figure is", () => {
    expect(tokens(1500, counters(), coverage())).toBe("1,5 тыс");
    expect(tokens(1500, counters(), coverage("partial"))).toBe("учтено 1,5 тыс");
    expect(tokens(0, counters({ known: false }), coverage("unknown"))).toBe("—");
    expect(tokens(0, counters({ events: 0 }), coverage())).toBe("0");
    expect(requests(counters({ requests: 7, requests_incomplete: true }))).toBe("7 · неполно");
    expect(requests(counters({ requests: 7 }))).toBe("7");
  });

  it("shows lost figures as unavailable only after they were known", () => {
    expect(lostData(null, report(counters({ known: false })))).toBe(false);
    expect(lostData(report(counters()), report(counters({ known: false })))).toBe(true);
    expect(lostData(report(counters()), report(counters()))).toBe(false);
  });

  it("names groups, deleted sessions and usage without a session", () => {
    expect(groupName("agent", "claude", {})).toBe("Claude Code");
    expect(groupName("session", "", {})).toBe("Без привязки к сессии");
    expect(groupName("session", "ses_123456", { ses_123456: "Работа" })).toBe("Работа");
    expect(groupName("session", "ses_abcdef", {})).toBe("Удалённая сессия abcdef");
  });

  it("counts sources by state", () => {
    const sources = (["read", "read", "rotated"] as const).map((state) => ({
      project_id: "p", agent: "claude", provider_session_id: "x", work_session_id: "s", state,
      detail: "" }));
    expect(sourceCounts({ ...coverage(), sources })).toBe("прочитан: 2, пробел после ротации: 1");
  });

  it("sums delivered answers per detail", () => {
    expect(deliveryModes([
      { mode: "full", tool: "project_findings", answers: 2, bytes: 3000, truncated: 0 },
      { mode: "compact", tool: "project_findings", answers: 3, bytes: 1500, truncated: 1 },
      { mode: "compact", tool: "project_file_context", answers: 1, bytes: 500, truncated: 1 },
    ])).toEqual([
      { mode: "compact", answers: 4, bytes: 2000, average: 500, truncated: 2 },
      { mode: "full", answers: 2, bytes: 3000, average: 1500, truncated: 0 },
    ]);
  });

  it("keeps cache reads out of the new tokens and shortens large numbers", () => {
    expect(worked(counters())).toBe(15);
    expect([compact(950), compact(1500), compact(2_400_000)]).toEqual(["950", "1,5 тыс", "2,4 млн"]);
  });
});
