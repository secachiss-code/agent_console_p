import { describe, expect, it } from "vitest";

import {
  FINDING_SEVERITIES,
  IndexView,
  renderIndexMatches,
  renderQuality,
  scopedNavigation,
  selectIndexProject,
  selectIndexQuery,
  showIndexResult,
  type CiProfileReport,
  type CodeSearchHit,
} from "../../src/views/index_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  href = "";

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

const PROJECT_A = "prj_alpha";
const PROJECT_B = "prj_beta";
const QUERY = "index symbol";

function hitA(overrides: Partial<CodeSearchHit> = {}): CodeSearchHit {
  return {
    project_id: PROJECT_A,
    path: "src/indexer.py",
    content_snippet: "class Indexer: ...",
    rank: 1.5,
    symbol_id: "sym_indexer",
    line: 12,
    ...overrides,
  };
}

function hitB(overrides: Partial<CodeSearchHit> = {}): CodeSearchHit {
  return {
    projectId: PROJECT_B,
    path: "src/search.py",
    content_snippet: "def find_symbol(...): ...",
    rank: 2.25,
    symbolId: "sym_find",
    line_start: 40,
    ...overrides,
  };
}

function failedReport(projectId?: string): CiProfileReport {
  return {
    ...(projectId === undefined ? {} : { project_id: projectId }),
    status: "failed",
    stages: [
      {
        name: "ruff",
        status: "failed",
        exit_code: 1,
        output: "src/search.py:40: error: unresolved name",
        findings: [
          {
            tool: "ruff",
            category: "lint",
            severity: "error",
            rule: "F821",
            path: "src/search.py",
            line_start: 40,
            col_start: 7,
            message: "undefined name 'find_symbol'",
            snippet: "return find_symbol(query)",
            project_id: projectId,
          },
        ],
      },
      {
        name: "pytest",
        status: "passed",
        exit_code: 0,
        output: "",
        findings: [],
      },
    ],
  };
}

describe("W14 index matches and profile report", () => {
  it("renders both matches and the one diagnostic with path, line, and severity", () => {
    const root = rootElement();

    renderIndexMatches(
      [hitA(), hitB({ projectId: PROJECT_A, project_id: PROJECT_A })],
      failedReport(),
      asRoot(root),
    );

    expect(root.dataset.view).toBe("index");
    expect(root.dataset.projectId).toBe(PROJECT_A);
    expect(root.dataset.status).toBe("failed");
    expect(root.dataset.empty).toBe("false");
    expect(root.dataset.matches).toBe("2");
    expect(root.dataset.diagnostics).toBe("1");

    const matches = byClass(root, "index-match");
    expect(matches).toHaveLength(2);
    expect(matches.map((match) => match.dataset.path)).toEqual([
      "src/indexer.py",
      "src/search.py",
    ]);
    expect(matches.map((match) => match.dataset.line)).toEqual(["12", "40"]);
    expect(root.textContent).toContain("src/indexer.py:12");
    expect(root.textContent).toContain("src/search.py:40");
    expect(root.textContent).toContain("class Indexer: ...");
    expect(root.textContent).toContain("def find_symbol(...): ...");

    const diagnostics = byClass(root, "index-diagnostic");
    expect(diagnostics).toHaveLength(1);
    expect(diagnostics[0]!.dataset.path).toBe("src/search.py");
    expect(diagnostics[0]!.dataset.line).toBe("40");
    expect(diagnostics[0]!.dataset.severity).toBe("error");
    expect(byClass(root, "index-diagnostic-location")[0]!.textContent).toBe(
      "src/search.py:40",
    );
    expect(byClass(root, "index-diagnostic-severity")[0]!.textContent).toBe(
      "error",
    );
    expect(root.textContent).toContain("undefined name 'find_symbol'");
    expect(root.textContent).toContain("F821");

    // Search and diagnostics are separate sections, not one mixed list.
    expect(byClass(root, "index-matches")).toHaveLength(1);
    expect(byClass(root, "index-diagnostics")).toHaveLength(1);
    expect(byClass(root, "index-matches")[0]!.dataset.count).toBe("2");
    expect(byClass(root, "index-diagnostics")[0]!.dataset.count).toBe("1");

    // Explicit job and stage statuses.
    expect(byClass(root, "index-status")[0]!.textContent).toBe("failed");
    expect(byClass(root, "index-status")[0]!.dataset.status).toBe("failed");
    const stages = byClass(root, "index-stage");
    expect(stages.map((stage) => stage.dataset.name)).toEqual([
      "ruff",
      "pytest",
    ]);
    expect(stages.map((stage) => stage.dataset.status)).toEqual([
      "failed",
      "passed",
    ]);
    expect(byClass(root, "index-stage-status").map((node) => node.textContent)).toEqual([
      "failed",
      "passed",
    ]);

    // Scoped I24 navigation keeps project, path, and line.
    const matchLink = byClass(root, "index-match-location")[0]!;
    expect(matchLink.dataset.projectId).toBe(PROJECT_A);
    expect(matchLink.dataset.path).toBe("src/indexer.py");
    expect(matchLink.dataset.line).toBe("12");
    expect(matchLink.href).toBe("#src/indexer.py:12");
    const diagnosticLink = byClass(root, "index-diagnostic-location")[0]!;
    expect(diagnosticLink.dataset.projectId).toBe(PROJECT_A);
    expect(diagnosticLink.href).toBe("#src/search.py:40");

    expect(FINDING_SEVERITIES).toEqual(["error", "warning", "info"]);
  });

  it("renders the contract entry point and the whole {items, quality} object", () => {
    const first = rootElement();
    renderQuality(
      [hitA(), hitB({ projectId: PROJECT_A, project_id: PROJECT_A })],
      failedReport(),
      asRoot(first),
    );
    expect(byClass(first, "index-match")).toHaveLength(2);
    expect(byClass(first, "index-diagnostic")).toHaveLength(1);

    const second = rootElement();
    renderIndexMatches(
      { items: [hitB()], quality: failedReport(PROJECT_B) },
      asRoot(second),
    );
    expect(second.dataset.projectId).toBe(PROJECT_B);
    expect(byClass(second, "index-match")).toHaveLength(1);
    expect(second.textContent).toContain("src/search.py:40");
    expect(second.textContent).not.toContain("src/indexer.py");
  });

  it("ignores the old query response after switching the project", () => {
    const root = rootElement();
    const view = new IndexView(asRoot(root));

    const tokenA = view.selectProject(PROJECT_A, QUERY);
    expect(view.showResult(tokenA, [hitA()], failedReport(PROJECT_A))).toBe(true);
    expect(root.dataset.projectId).toBe(PROJECT_A);

    const tokenB = view.selectProject(PROJECT_B, QUERY);
    expect(tokenB.generation).toBeGreaterThan(tokenA.generation);
    expect(view.showResult(tokenB, [hitB()], failedReport(PROJECT_B))).toBe(true);

    const image = root.children[0];
    const imageKey = root.dataset.key;
    const imageText = root.textContent;
    expect(image).toBeDefined();
    expect(root.dataset.projectId).toBe(PROJECT_B);
    expect(root.textContent).toContain("src/search.py:40");

    // The old A answer arrives last and must not change the B card.
    expect(view.showResult(tokenA, [hitA()], failedReport(PROJECT_A))).toBe(false);
    expect(view.lastRefusal).toBe("stale-selection");
    expect(root.children[0]).toBe(image);
    expect(root.dataset.key).toBe(imageKey);
    expect(root.dataset.projectId).toBe(PROJECT_B);
    expect(root.textContent).toBe(imageText);
    expect(root.textContent).not.toContain("src/indexer.py:12");
    expect(view.matches).toHaveLength(1);
    expect(view.matches[0]!.path).toBe("src/search.py");
  });

  it("refuses a forged current generation for another project or query", () => {
    const root = rootElement();
    const view = new IndexView(asRoot(root));
    const token = view.selectProject(PROJECT_B, QUERY);
    expect(view.showResult(token, [hitB()], failedReport(PROJECT_B))).toBe(true);

    const imageKey = root.dataset.key;
    const forged = {
      projectId: PROJECT_A,
      query: QUERY,
      generation: token.generation,
    };
    expect(view.showResult(forged, [hitA()], failedReport(PROJECT_A))).toBe(false);
    expect(view.lastRefusal).toBe("not-selected");
    expect(root.dataset.key).toBe(imageKey);
    expect(root.dataset.projectId).toBe(PROJECT_B);

    const otherQuery = {
      projectId: PROJECT_B,
      query: "another symbol",
      generation: token.generation,
    };
    expect(
      view.showResult(otherQuery, [hitB()], failedReport(PROJECT_B)),
    ).toBe(false);
    expect(view.lastRefusal).toBe("not-selected");
    expect(root.dataset.key).toBe(imageKey);
  });

  it("refuses a foreign project answer and narrows a mixed answer", () => {
    const root = rootElement();
    const view = new IndexView(asRoot(root));
    const token = view.selectProject(PROJECT_B, QUERY);

    expect(view.showResult(token, [hitA()], failedReport(PROJECT_A))).toBe(false);
    expect(view.lastRefusal).toBe("foreign-project");
    expect(root.children).toHaveLength(0);
    expect(view.matches).toHaveLength(0);

    expect(
      view.showResult(token, [hitA(), hitB()], failedReport()),
    ).toBe(true);
    expect(byClass(root, "index-match")).toHaveLength(1);
    expect(byClass(root, "index-match")[0]!.dataset.path).toBe("src/search.py");
    expect(root.textContent).not.toContain("src/indexer.py");
    expect(root.dataset.projectId).toBe(PROJECT_B);
  });

  it("keeps an explicit empty match list when the search finds nothing", () => {
    const root = rootElement();
    const view = new IndexView(asRoot(root));
    const token = view.selectProject(PROJECT_A, "missing symbol");

    expect(
      view.showResult(token, [], {
        status: "passed",
        stages: [{ name: "ruff", status: "passed", exit_code: 0, findings: [] }],
      }),
    ).toBe(true);

    expect(root.dataset.empty).toBe("true");
    expect(root.dataset.state).toBe("empty");
    expect(root.dataset.matches).toBe("0");
    expect(byClass(root, "index-match")).toEqual([]);
    expect(byClass(root, "index-match-list")).toEqual([]);
    expect(byClass(root, "index-empty")).toHaveLength(1);
    expect(byClass(root, "index-empty")[0]!.textContent).toBe(
      "No index matches for this query.",
    );
    expect(root.textContent).toContain("Matches 0");
    expect(view.empty).toBe(true);

    // Diagnostics stay in their own section even when the search is empty.
    const next = view.selectProject(PROJECT_A, "missing symbol");
    expect(
      view.showResult(next, [], {
        status: "failed",
        findings: [
          {
            severity: "warning",
            path: "src/indexer.py",
            line: 12,
            message: "index is stale",
          },
        ],
      }),
    ).toBe(true);
    expect(byClass(root, "index-match")).toEqual([]);
    expect(byClass(root, "index-diagnostic")).toHaveLength(1);
    expect(root.dataset.empty).toBe("true");
    expect(root.textContent).toContain("src/indexer.py:12");
  });

  it("supports shared helpers and scoped navigation", () => {
    const root = rootElement();
    const target = asRoot(root);

    const token = selectIndexQuery({ projectId: PROJECT_A, query: QUERY }, target);
    expect(showIndexResult(token, [hitA()], failedReport(PROJECT_A), target)).toBe(
      true,
    );
    expect(root.dataset.projectId).toBe(PROJECT_A);
    expect(byClass(root, "index-match")).toHaveLength(1);

    const projectToken = selectIndexProject(PROJECT_B, QUERY, target);
    expect(showIndexResult(projectToken, [hitB()], failedReport(PROJECT_B), target)).toBe(
      true,
    );
    expect(showIndexResult(token, [hitA()], failedReport(PROJECT_A), target)).toBe(
      false,
    );
    expect(byClass(root, "index-match")[0]!.dataset.path).toBe("src/search.py");

    const viewRoot = rootElement();
    const view = new IndexView(asRoot(viewRoot));
    const viewToken = view.selectProject(PROJECT_B, QUERY);
    expect(view.showResult(viewToken, [hitB()], failedReport(PROJECT_B))).toBe(
      true,
    );
    expect(view.matches[0]!.path).toBe("src/search.py");
    const navigation = view.navigate("src/search.py", 40, "diagnostic");
    expect(navigation).toMatchObject({
      projectId: PROJECT_B,
      path: "src/search.py",
      lineStart: 40,
      lineEnd: 40,
      kind: "diagnostic",
      href: "#src/search.py:40",
    });
    expect(view.navigate("/etc/passwd", 1)).toBeNull();
    expect(view.navigate("../outside.py", 1)).toBeNull();

    const built = scopedNavigation(view.diagnostics[0]!, PROJECT_B, 7);
    expect(built.projectId).toBe(PROJECT_B);
    expect(built.path).toBe("src/search.py");
    expect(built.lineStart).toBe(40);
    expect(built.generation).toBe(7);
  });
});
