import { describe, expect, it } from "vitest";

import type { StreamItem } from "../../src/contracts/stream";
import {
  renderStream,
  StreamView,
} from "../../src/views/stream_view";

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  className = "";

  open = false;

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

function byTag(element: FakeElement, tag: string): FakeElement[] {
  return descendants(element).filter(
    (node) => node.tagName === tag.toUpperCase(),
  );
}

function byClass(element: FakeElement, name: string): FakeElement[] {
  return descendants(element).filter((node) =>
    node.className.split(/\s+/).includes(name),
  );
}

interface Payload {
  readonly [key: string]: unknown;
}

function streamItem(
  kind: string,
  payload: Payload,
  options: {
    readonly tabId?: string;
    readonly source?: string;
  } = {},
): StreamItem {
  return {
    tab_id: options.tabId ?? "tab_w09",
    source: options.source ?? "claude",
    kind,
    payload_json: JSON.stringify(payload),
  };
}

function read(
  sessionId: string,
  path: string,
  options: { readonly type?: string } = {},
): StreamItem {
  return streamItem("read", {
    type: options.type ?? "read",
    session_id: sessionId,
    path,
    summary: `Read ${path}`,
    metadata: `size=<b>${path}</b>`,
  });
}

function failure(sessionId: string): StreamItem {
  return streamItem("tool_failure", {
    type: "tool",
    session_id: sessionId,
    summary: 'Tool failed <img src=x onerror="globalThis.pwned=true">',
    error: "<script>globalThis.pwned=true</script>",
  });
}

function htmlText(sessionId: string): StreamItem {
  return streamItem("text", {
    type: "text",
    session_id: sessionId,
    summary: "<b>not markup</b>",
    text: "<iframe src=javascript:alert(1)></iframe>",
  });
}

describe("W09 normalized Stream", () => {
  it("groups adjacent reads and keeps a failed tool call as a separate disclosure", () => {
    const root = rootElement();
    const items = [
      read("s1", "a.ts"),
      read("s1", "b.ts"),
      failure("s1"),
      htmlText("s1"),
    ];

    renderStream(items, asRoot(root));

    const top = root.children;
    expect(top).toHaveLength(3);
    const group = top[0]!;
    expect(group.tagName).toBe("DETAILS");
    expect(group.dataset.grouped).toBe("true");
    expect(group.dataset.sessionId).toBe("s1");
    expect(group.dataset.count).toBe("2");
    expect(byClass(group, "stream-group-item-row").map((row) => row.textContent)).toEqual([
      "Read a.ts",
      "Read b.ts",
    ]);

    const error = top[1]!;
    expect(error.className).toContain("stream-error");
    expect(byClass(group, "stream-error")).toEqual([]);
    expect(byTag(error, "img")).toEqual([]);
    const errorSummary = byTag(error, "summary")[0]!;
    expect(errorSummary.textContent).toContain("Tool failed");
    expect(errorSummary.textContent).toContain("<img");
    expect(errorSummary.tabIndex).toBe(0);
    expect(error.open).toBe(false);
    expect(error.textContent).toContain("<script>globalThis.pwned=true</script>");
    expect(byTag(error, "script")).toEqual([]);

    const text = top[2]!;
    expect(text.textContent).toContain("<b>not markup</b>");
    expect(text.textContent).toContain("<iframe");
    expect(byTag(root, "b")).toEqual([]);
    expect(byTag(root, "iframe")).toEqual([]);
  });

  it("preserves read/read/failure/text order and treats angle brackets as text", () => {
    const root = rootElement();
    const view = new StreamView(asRoot(root));

    view.renderStream([
      read("s2", "<first>.ts"),
      read("s2", "<second>.ts"),
      failure("s2"),
      htmlText("s2"),
    ]);

    const top = root.children;
    expect(top.map((node) => node.className.split(/\s+/)[0])).toEqual([
      "stream-entry",
      "stream-entry",
      "stream-entry",
    ]);
    expect(top[0]!.dataset.grouped).toBe("true");
    expect(top[1]!.className).toContain("stream-error");
    expect(top[2]!.textContent).toContain("<b>not markup</b>");
    expect(root.textContent).toContain("Read <first>.ts");
    expect(root.textContent).toContain("Read <second>.ts");
    expect(byTag(root, "first")).toEqual([]);
    expect(byTag(root, "second")).toEqual([]);
    expect(byTag(root, "script")).toEqual([]);
    expect(byTag(root, "img")).toEqual([]);
  });

  it("does not merge reads from different sessions or different types", () => {
    const root = rootElement();
    renderStream(
      [
        read("s1", "a.ts"),
        read("s2", "b.ts"),
        read("s1", "c.ts"),
        read("s1", "d.ts", { type: "search" }),
        read("s1", "e.ts", { type: "search" }),
      ],
      asRoot(root),
    );

    expect(root.children).toHaveLength(4);
    expect(root.children.map((node) => node.dataset.sessionId)).toEqual([
      "s1",
      "s2",
      "s1",
      "s1",
    ]);
    expect(root.children[0]!.dataset.grouped).toBeUndefined();
    expect(root.children[1]!.dataset.grouped).toBeUndefined();
    expect(root.children[2]!.dataset.grouped).toBeUndefined();
    expect(root.children[3]!.dataset.grouped).toBe("true");
    expect(root.children[3]!.dataset.count).toBe("2");
    expect(root.children[3]!.textContent).toContain("Read d.ts");
    expect(root.children[3]!.textContent).toContain("Read e.ts");
  });
});
