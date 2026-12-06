import { describe, expect, it } from "vitest";

import {
  ConceptView,
  openConcept,
  renderRevision,
  showConcept,
  type ConceptRevisionView,
} from "../../src/views/concept_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  tabIndex = -1;

  href = "";

  rel = "";

  target = "";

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

function byTag(element: FakeElement, tag: string): FakeElement[] {
  return descendants(element).filter(
    (node) => node.tagName === tag.toUpperCase(),
  );
}

const PROJECT = "prj_w12";
const SLUG = "index-strategy";

const OLD_BODY = "# Index strategy\n\nUse the old plan from revision one.";
const NEW_BODY = [
  "# Index strategy",
  "",
  "Use **covering indexes** for the hot predicate.",
  "",
  "See [the query planner](https://sqlite.org/queryplanner.html).",
].join("\n");

const OLD_SOURCES = [
  { url: "https://old.test/plan", title: "Old plan" },
];

const NEW_SOURCES = [
  { url: "https://sqlite.org/queryplanner.html", title: "Query planner" },
  {
    url: "https://example.test/covering-index",
    title: "Covering index",
  },
];

function conceptWithTwoRevisions(
  overrides: Partial<ConceptRevisionView> = {},
): ConceptRevisionView {
  return {
    projectId: PROJECT,
    slug: SLUG,
    currentRevision: 2,
    status: "verified",
    revisions: [
      {
        revision_num: 1,
        revision_id: "rev_one",
        title: "Index strategy (old)",
        markdown_content: OLD_BODY,
        sources: OLD_SOURCES,
        status: "superseded",
      },
      {
        revision_num: 2,
        revision_id: "rev_two",
        title: "Index strategy",
        markdown_content: NEW_BODY,
        sources: NEW_SOURCES,
        status: "verified",
      },
    ],
    ...overrides,
  };
}

describe("W12 concept revision", () => {
  it("opens by slug and renders the current revision, body, and two source links", () => {
    const root = rootElement();
    const view = new ConceptView(asRoot(root));
    view.load([conceptWithTwoRevisions()]);

    expect(view.open(SLUG)).toBe(true);

    expect(root.dataset.projectId).toBe(PROJECT);
    expect(root.dataset.slug).toBe(SLUG);
    expect(root.dataset.revision).toBe("2");
    expect(root.dataset.conceptKey).toBe(`${PROJECT}:${SLUG}:2`);

    expect(byClass(root, "concept-slug")[0]!.textContent).toBe(SLUG);
    expect(byClass(root, "concept-revision")[0]!.textContent).toBe(
      "Revision 2",
    );
    expect(byClass(root, "concept-title")[0]!.textContent).toBe(
      "Index strategy",
    );
    expect(byClass(root, "concept-body")[0]!.textContent).toContain(
      "Use covering indexes for the hot predicate.",
    );
    expect(byClass(root, "concept-body")[0]!.textContent).not.toContain(
      "old plan from revision one",
    );

    const links = byClass(root, "concept-source-link").filter(
      (node) => node.tagName === "A",
    );
    expect(links).toHaveLength(2);
    expect(links.map((link) => link.textContent)).toEqual([
      "Query planner",
      "Covering index",
    ]);
    expect(links.map((link) => link.href)).toEqual([
      "https://sqlite.org/queryplanner.html",
      "https://example.test/covering-index",
    ]);
    expect(byClass(root, "concept-sources")[0]!.dataset.count).toBe("2");

    expect(view.currentRevision).toBe(2);
    expect(view.slug).toBe(SLUG);
    expect(view.projectId).toBe(PROJECT);
    expect(view.body).toBe(NEW_BODY);
    expect(view.sources.map((source) => source.label)).toEqual([
      "Query planner",
      "Covering index",
    ]);
    expect(view.domKey).toBe(`${PROJECT}:${SLUG}:2`);
  });

  it("distinguishes two revisions of the same slug by their DOM keys", () => {
    const root = rootElement();
    const view = new ConceptView(asRoot(root));
    view.load([conceptWithTwoRevisions()]);

    expect(view.open(SLUG, 1)).toBe(true);
    const firstKey = root.dataset.conceptKey;
    expect(firstKey).toBe(`${PROJECT}:${SLUG}:1`);
    expect(root.dataset.revision).toBe("1");
    expect(byClass(root, "concept-body")[0]!.textContent).toContain(
      "old plan from revision one",
    );
    expect(byClass(root, "concept-source-link").filter(
      (node) => node.tagName === "A",
    )).toHaveLength(1);

    expect(view.open(SLUG, 2)).toBe(true);
    const secondKey = root.dataset.conceptKey;
    expect(secondKey).toBe(`${PROJECT}:${SLUG}:2`);
    expect(secondKey).not.toBe(firstKey);
    expect(byClass(root, "concept-body")[0]!.textContent).toContain(
      "covering indexes",
    );

    expect(view.open(SLUG, 9)).toBe(false);
    expect(view.lastRefusal).toBe("not-found");
    expect(root.dataset.conceptKey).toBe(secondKey);
    expect(view.currentRevision).toBe(2);
  });

  it("uses the shared entry points and keeps label/URL pairs verbatim", () => {
    const root = rootElement();
    const target = asRoot(root);
    showConcept(conceptWithTwoRevisions(), target);

    expect(root.dataset.conceptKey).toBe(`${PROJECT}:${SLUG}:2`);
    const links = byClass(root, "concept-source-link").filter(
      (node) => node.tagName === "A",
    );
    expect(links.map((link) => [link.textContent, link.href])).toEqual([
      ["Query planner", "https://sqlite.org/queryplanner.html"],
      ["Covering index", "https://example.test/covering-index"],
    ]);

    const otherRoot = rootElement();
    expect(
      openConcept(SLUG, [conceptWithTwoRevisions()], asRoot(otherRoot), 1),
    ).toBe(true);
    expect(otherRoot.dataset.conceptKey).toBe(`${PROJECT}:${SLUG}:1`);

    const renderedRoot = rootElement();
    renderRevision(2, NEW_SOURCES, asRoot(renderedRoot));
    expect(byClass(renderedRoot, "concept-revision")[0]!.textContent).toBe(
      "Revision 2",
    );
    expect(
      byClass(renderedRoot, "concept-source-link").filter(
        (node) => node.tagName === "A",
      ).map((link) => link.textContent),
    ).toEqual(["Query planner", "Covering index"]);
  });

  it("renders a K05-shaped revision with a nested body and source tuple", () => {
    const root = rootElement();
    const view = new ConceptView(asRoot(root));
    view.showConcept({
      project_id: PROJECT,
      concept_slug: SLUG,
      current_revision: {
        revision_id: "rev_k05",
        revision_num: 2,
        body: {
          title: "Nested index strategy",
          markdown_content: "Covering indexes from the nested body.",
          sources: [
            { url: "https://sqlite.org/queryplanner.html", title: "Query planner" },
            { url: "https://example.test/covering-index", title: "Covering index" },
          ],
        },
      },
    });

    expect(root.dataset.conceptKey).toBe(`${PROJECT}:${SLUG}:2`);
    expect(byClass(root, "concept-title")[0]!.textContent).toBe(
      "Nested index strategy",
    );
    expect(byClass(root, "concept-body")[0]!.textContent).toContain(
      "Covering indexes from the nested body.",
    );
    expect(
      byClass(root, "concept-source-link").filter(
        (node) => node.tagName === "A",
      ).map((link) => [link.textContent, link.href]),
    ).toEqual([
      ["Query planner", "https://sqlite.org/queryplanner.html"],
      ["Covering index", "https://example.test/covering-index"],
    ]);
  });

  it("renders markdown text and only safe links without creating script nodes", () => {
    const root = rootElement();
    const view = new ConceptView(asRoot(root));
    view.showConcept({
      projectId: PROJECT,
      slug: "hostile",
      currentRevision: 1,
      markdown: [
        "# Hostile body",
        "",
        "<script>globalThis.pwned = true</script>",
        "",
        "[bad](javascript:alert(1))",
        "",
        "[good](https://sqlite.org)",
        "",
        "`x < y`",
      ].join("\n"),
      sources: [
        { url: "javascript:alert(1)", title: "Bad source" },
        { url: "https://safe.test/source", title: "Safe source" },
      ],
    });

    expect(byTag(root, "script")).toEqual([]);
    const body = byClass(root, "concept-body")[0]!;
    expect(body.textContent).toContain(
      "<script>globalThis.pwned = true</script>",
    );
    expect(body.textContent).toContain("bad");
    expect(body.textContent).toContain("x < y");

    const markdownLinks = byClass(root, "md-link");
    expect(markdownLinks.map((link) => link.href)).toEqual([
      "https://sqlite.org",
    ]);
    expect(
      markdownLinks.some((link) => link.href.startsWith("javascript:")),
    ).toBe(false);

    const sourceLinks = byClass(root, "concept-source-link");
    const safe = sourceLinks.filter((node) => node.tagName === "A");
    const unsafe = sourceLinks.filter((node) => node.tagName === "SPAN");
    expect(safe.map((link) => [link.textContent, link.href])).toEqual([
      ["Safe source", "https://safe.test/source"],
    ]);
    expect(unsafe.map((node) => node.textContent)).toEqual(["Bad source"]);
    expect(unsafe[0]!.dataset.unsafe).toBe("true");
  });

  it("keeps the saved concept when a research job fails", () => {
    const root = rootElement();
    const view = new ConceptView(asRoot(root));
    view.load([conceptWithTwoRevisions()]);
    expect(view.open(SLUG, 2)).toBe(true);

    const savedKey = root.dataset.conceptKey;
    const savedBody = byClass(root, "concept-body")[0]!.textContent;
    const savedSources = byClass(root, "concept-source-link").filter(
      (node) => node.tagName === "A",
    ).map((link) => [link.textContent, link.href]);

    view.showResearch({
      state: "queued",
      status: "queued",
      progress_pct: 10,
      stage_label: "search",
    });
    expect(root.dataset.conceptKey).toBe(savedKey);
    expect(byClass(root, "concept-body")[0]!.textContent).toBe(savedBody);
    expect(byClass(root, "concept-research")[0]!.dataset.state).toBe("queued");
    expect(root.textContent).toContain("Research queued");
    expect(root.textContent).toContain("Progress: 10%");
    expect(root.textContent).toContain("Stage: search");

    view.showResearch({
      state: "terminal",
      status: "failed",
      body: "# WRONG replacement",
      sources: [{ url: "https://wrong.test", title: "Wrong source" }],
      error: {
        code: "provider_denied",
        message: "Access was denied",
        retryable: false,
      },
    });

    expect(root.dataset.conceptKey).toBe(savedKey);
    expect(view.currentRevision).toBe(2);
    expect(view.body).toBe(NEW_BODY);
    expect(byClass(root, "concept-body")[0]!.textContent).toBe(savedBody);
    expect(root.textContent).not.toContain("WRONG replacement");
    expect(root.textContent).not.toContain("Wrong source");
    expect(
      byClass(root, "concept-source-link").filter(
        (node) => node.tagName === "A",
      ).map((link) => [link.textContent, link.href]),
    ).toEqual(savedSources);

    const research = byClass(root, "concept-research")[0]!;
    expect(research.dataset.state).toBe("failed");
    expect(research.dataset.status).toBe("failed");
    expect(root.textContent).toContain("Research failed");
    expect(root.textContent).toContain("provider_denied");
    expect(root.textContent).toContain("Access was denied");
  });
});
