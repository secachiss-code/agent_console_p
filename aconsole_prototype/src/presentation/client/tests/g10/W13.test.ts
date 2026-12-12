import { describe, expect, it } from "vitest";

import {
  USAGE_DIMENSIONS,
  UsageView,
  renderUsage,
  selectUsage,
  selectUsageDimension,
  showUsage,
  type UsageTotals,
} from "../../src/views/token_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  private ownText = "";

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  get textContent(): string {
    return this.ownText + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value: string) {
    this.ownText = String(value);
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    this.children.length = 0;
    this.children.push(...nodes);
  }
}

class FakeDocument {
  createElement(tag: string): FakeElement {
    return new FakeElement(tag.toUpperCase(), this);
  }
}

function rootElement(): FakeElement {
  return new FakeDocument().createElement("div");
}

function asRoot(element: FakeElement): HTMLElement {
  return element as unknown as HTMLElement;
}

function descendants(element: FakeElement): FakeElement[] {
  const found: FakeElement[] = [];
  for (const child of element.children) {
    found.push(child, ...descendants(child));
  }
  return found;
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) =>
    node.className.split(/\s+/).includes(name),
  );
}

function slices(root: FakeElement): FakeElement[] {
  return byClass(root, "usage-slice");
}

function sliceKeys(root: FakeElement): string[] {
  return slices(root).map((slice) => slice.dataset.key ?? "");
}

function sliceByKey(root: FakeElement, key: string): FakeElement {
  const found = slices(root).find((slice) => slice.dataset.key === key);
  if (found === undefined) {
    throw new Error(`No usage slice ${key}`);
  }
  return found;
}

function sliceMetric(
  root: FakeElement,
  key: string,
  metric: string,
): FakeElement {
  const found = byClass(sliceByKey(root, key), "usage-metric").find(
    (row) => row.dataset.metric === metric,
  );
  if (found === undefined) {
    throw new Error(`No metric ${metric} in slice ${key}`);
  }
  return found;
}

function sliceValue(
  root: FakeElement,
  key: string,
  metric: string,
): string {
  const row = sliceMetric(root, key, metric);
  return byClass(row, "usage-metric-value")[0]?.textContent ?? "";
}

function sliceRaw(
  root: FakeElement,
  key: string,
  metric: string,
): string {
  return sliceMetric(root, key, metric).dataset.value ?? "";
}

function metricSum(
  root: FakeElement,
  metric: string,
): number {
  return byClass(root, "usage-metric")
    .filter((row) => row.dataset.metric === metric)
    .reduce((sum, row) => {
      const raw = row.dataset.value ?? "0";
      return sum + Number(raw);
    }, 0);
}

const PROJECT_A = "prj_alpha";
const PROJECT_B = "prj_beta";
const CLAUDE = "claude";
const CODEX = "codex";
const SESSION_A_CLAUDE = "ses_alpha_claude";
const SESSION_A_CODEX = "ses_alpha_codex";
const SESSION_B_CLAUDE = "ses_beta_claude";
const SESSION_B_CODEX = "ses_beta_codex";
const PERIOD_A = "2026-W49";
const PERIOD_B = "2026-W50";

/** Provider slice scoped to project A: claude has the control 25%. */
function providerRowsA(): readonly UsageTotals[] {
  return [
    {
      projectId: PROJECT_A,
      providerId: CLAUDE,
      sessionId: SESSION_A_CLAUDE,
      period: PERIOD_A,
      eventCount: 2,
      freshInputTokens: 100,
      cacheReadTokens: 25,
      cacheWriteTokens: 5,
      outputTokens: 40,
      totalInputTokens: 130,
      totalTokens: 170,
      mcpCalls: 3,
      mcpBytes: 512,
      costUsdEst: 0.12,
    },
    {
      projectId: PROJECT_A,
      providerId: CODEX,
      sessionId: SESSION_A_CODEX,
      period: PERIOD_A,
      eventCount: 1,
      freshInputTokens: 80,
      cacheReadTokens: 8,
      cacheWriteTokens: 2,
      outputTokens: 20,
      totalInputTokens: 90,
      totalTokens: 110,
      mcpCalls: 1,
      mcpBytes: 128,
      costUsdEst: 0.04,
    },
  ];
}

/** Provider slice across both projects, already aggregated by the server. */
function providerRowsAll(): readonly UsageTotals[] {
  return [
    {
      providerId: CLAUDE,
      eventCount: 7,
      freshInputTokens: 1000,
      cacheReadTokens: 115,
      cacheWriteTokens: 15,
      outputTokens: 240,
      totalInputTokens: 1130,
      totalTokens: 1370,
      mcpCalls: 6,
      mcpBytes: 1024,
      costUsdEst: 0.7,
    },
    {
      providerId: CODEX,
      eventCount: 2,
      freshInputTokens: 130,
      cacheReadTokens: 8,
      cacheWriteTokens: 2,
      outputTokens: 30,
      totalInputTokens: 140,
      totalTokens: 170,
      mcpCalls: 2,
      mcpBytes: 256,
      costUsdEst: 0.08,
    },
  ];
}

/** Session slice scoped to project A. Its sums equal the project A row. */
function sessionRowsA(): readonly UsageTotals[] {
  return [
    {
      projectId: PROJECT_A,
      sessionId: SESSION_A_CLAUDE,
      period: PERIOD_A,
      eventCount: 2,
      freshInputTokens: 100,
      cacheReadTokens: 25,
      cacheWriteTokens: 5,
      outputTokens: 40,
      totalInputTokens: 130,
      totalTokens: 170,
      mcpCalls: 3,
      mcpBytes: 512,
      costUsdEst: 0.12,
    },
    {
      projectId: PROJECT_A,
      sessionId: SESSION_A_CODEX,
      period: PERIOD_A,
      eventCount: 1,
      freshInputTokens: 80,
      cacheReadTokens: 8,
      cacheWriteTokens: 2,
      outputTokens: 20,
      totalInputTokens: 90,
      totalTokens: 110,
      mcpCalls: 1,
      mcpBytes: 128,
      costUsdEst: 0.04,
    },
  ];
}

/** Project slice: two projects, each a confirmed server total. */
function projectRows(): readonly UsageTotals[] {
  return [
    {
      projectId: PROJECT_A,
      eventCount: 3,
      freshInputTokens: 180,
      cacheReadTokens: 33,
      cacheWriteTokens: 7,
      outputTokens: 60,
      totalInputTokens: 220,
      totalTokens: 280,
      mcpCalls: 4,
      mcpBytes: 640,
      costUsdEst: 0.16,
    },
    {
      projectId: PROJECT_B,
      eventCount: 6,
      freshInputTokens: 950,
      cacheReadTokens: 90,
      cacheWriteTokens: 10,
      outputTokens: 210,
      totalInputTokens: 1050,
      totalTokens: 1260,
      mcpCalls: 2,
      mcpBytes: 256,
      costUsdEst: 0.58,
    },
  ];
}

function projectBRow(): UsageTotals {
  return projectRows()[1]!;
}

/** Period slice: one server total per week, no cross-period addition. */
function periodRows(): readonly UsageTotals[] {
  return [
    { ...projectRows()[0]!, period: PERIOD_A },
    { ...projectRows()[1]!, period: PERIOD_B },
  ];
}

describe("W13 token usage aggregates", () => {
  it("switches provider/session/project/period slices and takes the share of all input", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const providerToken = view.select({
      projectId: PROJECT_A,
      dimension: "provider",
    });
    expect(view.showUsage(providerToken, providerRowsA())).toBe(true);

    expect(root.dataset.dimension).toBe("provider");
    expect(root.dataset.projectId).toBe(PROJECT_A);
    expect(root.dataset.empty).toBe("false");
    expect(sliceKeys(root)).toEqual([CLAUDE, CODEX]);
    expect(sliceValue(root, CLAUDE, "fresh_input_tokens")).toBe("100");
    expect(sliceValue(root, CLAUDE, "cache_read_tokens")).toBe("25");
    expect(sliceValue(root, CLAUDE, "cache_read_pct")).toBe("19.23%");
    expect(sliceRaw(root, CLAUDE, "cache_read_pct")).toBe("19.23");
    expect(byClass(root, "usage-cache-share")[0]!.dataset.value).toBe("19.23");
    expect(root.textContent).toContain("19.23%");
    expect(root.textContent).not.toContain("prj_beta");

    const sessionToken = view.select({
      projectId: PROJECT_A,
      dimension: "session",
    });
    expect(view.showUsage(sessionToken, sessionRowsA())).toBe(true);
    expect(root.dataset.dimension).toBe("session");
    expect(sliceKeys(root)).toEqual([
      SESSION_A_CLAUDE,
      SESSION_A_CODEX,
    ]);
    expect(metricSum(root, "fresh_input_tokens")).toBe(180);
    expect(metricSum(root, "cache_read_tokens")).toBe(33);
    expect(sliceValue(root, SESSION_A_CLAUDE, "cache_read_pct")).toBe("19.23%");

    const projectToken = view.select({ dimension: "project" });
    expect(view.showUsage(projectToken, projectRows())).toBe(true);
    expect(root.dataset.dimension).toBe("project");
    expect(sliceKeys(root)).toEqual([PROJECT_A, PROJECT_B]);
    expect(sliceValue(root, PROJECT_A, "total_tokens")).toBe("280");
    expect(sliceValue(root, PROJECT_B, "total_tokens")).toBe("1260");
    expect(sliceValue(root, PROJECT_A, "cache_read_pct")).toBe("15%");
    expect(sliceValue(root, PROJECT_B, "cache_read_pct")).toBe("8.57%");

    const periodToken = view.select({ dimension: "period" });
    expect(view.showUsage(periodToken, periodRows())).toBe(true);
    expect(root.dataset.dimension).toBe("period");
    expect(sliceKeys(root)).toEqual([PERIOD_A, PERIOD_B]);
    expect(sliceValue(root, PERIOD_A, "fresh_input_tokens")).toBe("180");
    expect(sliceValue(root, PERIOD_B, "cache_read_tokens")).toBe("90");
    expect(sliceValue(root, PERIOD_A, "cache_read_pct")).toBe("15%");

    expect(USAGE_DIMENSIONS).toEqual([
      "project",
      "session",
      "provider",
      "period",
    ]);
  });

  it("keeps the current project when a slow earlier provider response arrives", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const providerToken = view.select({
      projectId: PROJECT_A,
      dimension: "provider",
    });
    const projectToken = view.select({
      projectId: PROJECT_B,
      dimension: "project",
    });

    expect(projectToken.generation).toBeGreaterThan(providerToken.generation);
    expect(view.showUsage(projectToken, [projectBRow()])).toBe(true);

    const imageKey = root.dataset.key;
    const imageText = root.textContent;
    const imageProject = root.dataset.projectId;
    expect(imageProject).toBe(PROJECT_B);
    expect(root.textContent).toContain("1260");

    expect(view.showUsage(providerToken, providerRowsA())).toBe(false);
    expect(view.lastRefusal).toBe("stale-filter");
    expect(root.dataset.key).toBe(imageKey);
    expect(root.dataset.projectId).toBe(imageProject);
    expect(root.textContent).toBe(imageText);
    expect(root.textContent).not.toContain("prj_alpha");
    expect(view.rows).toHaveLength(1);
    expect(view.totals?.totalTokens).toBe(1260);
  });

  it("refuses a foreign project response and never adds its counters", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const token = view.select({
      projectId: PROJECT_B,
      dimension: "project",
    });
    expect(view.showUsage(token, [projectBRow()])).toBe(true);
    const imageKey = root.dataset.key;
    const imageText = root.textContent;

    expect(view.showUsage(token, [projectRows()[0]!])).toBe(false);
    expect(view.lastRefusal).toBe("foreign-project");
    expect(root.dataset.key).toBe(imageKey);
    expect(root.dataset.projectId).toBe(PROJECT_B);
    expect(root.textContent).toBe(imageText);
    expect(root.textContent).not.toContain("prj_alpha");
    expect(root.textContent).not.toContain("280");

    // A mixed response is scoped to the selected project instead of summing
    // the foreign row into the visible total.
    expect(view.showUsage(token, projectRows())).toBe(true);
    expect(sliceKeys(root)).toEqual([PROJECT_B]);
    expect(sliceValue(root, PROJECT_B, "total_tokens")).toBe("1260");
    expect(root.textContent).not.toContain("prj_alpha");
    expect(metricSum(root, "fresh_input_tokens")).toBe(950);
    expect(metricSum(root, "cache_read_tokens")).toBe(90);
  });

  it("renders server totals verbatim and leaves a zero-denominator share empty", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const token = view.select({
      projectId: PROJECT_A,
      dimension: "project",
    });
    expect(
      view.showUsage(token, [
        {
          projectId: PROJECT_A,
          eventCount: 1,
          freshInputTokens: 100,
          cacheReadTokens: 25,
          outputTokens: 1,
          totalTokens: 999,
        },
      ]),
    ).toBe(true);

    // The server total 999 wins over an invented 100 + 25 + 1.
    expect(sliceValue(root, PROJECT_A, "total_tokens")).toBe("999");
    expect(sliceValue(root, PROJECT_A, "total_input_tokens")).toBe("125");
    expect(sliceValue(root, PROJECT_A, "cache_read_pct")).toBe("20%");

    const zeroToken = view.select({
      projectId: PROJECT_A,
      dimension: "project",
    });
    expect(
      view.showUsage(zeroToken, [
        {
          projectId: PROJECT_A,
          eventCount: 1,
          freshInputTokens: 0,
          cacheReadTokens: 0,
          outputTokens: 1,
        },
      ]),
    ).toBe(true);
    expect(sliceValue(root, PROJECT_A, "cache_read_pct")).toBe("—");
    expect(sliceRaw(root, PROJECT_A, "cache_read_pct")).toBe("");
    expect(root.dataset.empty).toBe("false");
  });

  it("keeps an explicit empty state until a confirmed response arrives", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const token = view.select({
      projectId: PROJECT_A,
      dimension: "provider",
    });
    expect(view.showUsage(token, null)).toBe(true);
    expect(view.empty).toBe(true);
    expect(root.dataset.empty).toBe("true");
    expect(root.dataset.state).toBe("empty");
    expect(byClass(root, "usage-empty")).toHaveLength(1);
    expect(slices(root)).toEqual([]);
    expect(root.textContent).toContain("No token usage for this scope.");
    expect(root.textContent).not.toContain("0%");

    const next = view.selectDimension("provider");
    expect(view.showUsage(next, providerRowsA())).toBe(true);
    expect(view.empty).toBe(false);
    expect(root.dataset.empty).toBe("false");
    expect(byClass(root, "usage-empty")).toEqual([]);
    expect(sliceValue(root, CLAUDE, "cache_read_pct")).toBe("19.23%");
    expect(sliceKeys(root)).toEqual([CLAUDE, CODEX]);
  });

  it("supports the one-argument usageByProvider snippet without re-summing", () => {
    const root = rootElement();
    renderUsage(
      {
        [CLAUDE]: {
          providerId: CLAUDE,
          eventCount: 2,
          freshInputTokens: 100,
          cacheReadTokens: 25,
          outputTokens: 40,
          totalTokens: 170,
        },
        [CODEX]: {
          providerId: CODEX,
          eventCount: 1,
          freshInputTokens: 80,
          cacheReadTokens: 8,
          outputTokens: 20,
          totalTokens: 110,
        },
      },
      asRoot(root),
    );

    expect(root.dataset.dimension).toBe("provider");
    expect(root.dataset.empty).toBe("false");
    expect(sliceKeys(root)).toEqual([CLAUDE, CODEX]);
    expect(sliceValue(root, CLAUDE, "cache_read_pct")).toBe("20%");
    expect(sliceValue(root, CODEX, "cache_read_pct")).toBe("9.09%");
    expect(metricSum(root, "total_tokens")).toBe(280);
  });

  it("matches provider, project, and period sums across two providers and projects", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const providerToken = view.select({ dimension: "provider" });
    expect(view.showUsage(providerToken, providerRowsAll())).toBe(true);
    expect(sliceKeys(root)).toEqual([CLAUDE, CODEX]);
    expect(sliceValue(root, CLAUDE, "fresh_input_tokens")).toBe("1000");
    expect(sliceValue(root, CLAUDE, "cache_read_tokens")).toBe("115");
    expect(sliceValue(root, CLAUDE, "cache_read_pct")).toBe("10.18%");
    expect(sliceValue(root, CODEX, "fresh_input_tokens")).toBe("130");
    expect(metricSum(root, "fresh_input_tokens")).toBe(1130);
    expect(metricSum(root, "cache_read_tokens")).toBe(123);

    const projectToken = view.select({ dimension: "project" });
    expect(view.showUsage(projectToken, projectRows())).toBe(true);
    expect(metricSum(root, "fresh_input_tokens")).toBe(1130);
    expect(metricSum(root, "cache_read_tokens")).toBe(123);
    expect(sliceValue(root, PROJECT_A, "fresh_input_tokens")).toBe("180");
    expect(sliceValue(root, PROJECT_B, "fresh_input_tokens")).toBe("950");

    const periodToken = view.select({ dimension: "period" });
    expect(view.showUsage(periodToken, periodRows())).toBe(true);
    expect(metricSum(root, "fresh_input_tokens")).toBe(1130);
    expect(metricSum(root, "cache_read_tokens")).toBe(123);
    expect(sliceValue(root, PERIOD_A, "cache_read_tokens")).toBe("33");
    expect(sliceValue(root, PERIOD_B, "cache_read_tokens")).toBe("90");
  });

  it("scopes one server response through provider, session, project, and period", () => {
    const root = rootElement();
    const view = new UsageView(asRoot(root));

    const providerToken = view.select({
      dimension: "provider",
      providerId: CLAUDE,
    });
    expect(view.showUsage(providerToken, providerRowsAll())).toBe(true);
    expect(sliceKeys(root)).toEqual([CLAUDE]);
    expect(root.textContent).not.toContain(CODEX);

    const sessionToken = view.select({
      dimension: "session",
      sessionId: SESSION_A_CLAUDE,
    });
    expect(view.showUsage(sessionToken, providerRowsA())).toBe(true);
    expect(sliceKeys(root)).toEqual([SESSION_A_CLAUDE]);
    expect(root.textContent).not.toContain(SESSION_A_CODEX);

    const projectToken = view.select({
      dimension: "project",
      projectId: PROJECT_A,
    });
    expect(view.showUsage(projectToken, projectRows())).toBe(true);
    expect(sliceKeys(root)).toEqual([PROJECT_A]);
    expect(root.textContent).not.toContain(PROJECT_B);

    const periodToken = view.select({
      dimension: "period",
      periodKey: PERIOD_B,
    });
    expect(view.showUsage(periodToken, periodRows())).toBe(true);
    expect(sliceKeys(root)).toEqual([PERIOD_B]);
    expect(sliceValue(root, PERIOD_B, "fresh_input_tokens")).toBe("950");
    expect(root.textContent).not.toContain(PERIOD_A);
  });

  it("shares one selection gate through the exported helpers", () => {
    const root = rootElement();
    const target = asRoot(root);

    const providerToken = selectUsage(
      { projectId: PROJECT_A, dimension: "provider" },
      target,
    );
    expect(showUsage(providerToken, providerRowsA(), target)).toBe(true);
    expect(root.dataset.dimension).toBe("provider");

    const projectToken = selectUsageDimension("project", {}, target);
    expect(projectToken.generation).toBeGreaterThan(providerToken.generation);
    expect(showUsage(projectToken, projectRows(), target)).toBe(true);
    expect(root.dataset.dimension).toBe("project");
    expect(sliceKeys(root)).toEqual([PROJECT_A, PROJECT_B]);

    expect(showUsage(providerToken, providerRowsA(), target)).toBe(false);
    expect(sliceKeys(root)).toEqual([PROJECT_A, PROJECT_B]);
    expect(root.textContent).toContain("1260");
  });
});
