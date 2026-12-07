import { describe, expect, it } from "vitest";

import {
  ComposerView,
  renderAttachment,
  type AttachmentReceipt,
} from "../../src/views/composer_view";

type Listener = (event: Event) => void;

class FakeElement {
  readonly children: FakeElement[] = [];

  readonly dataset: Record<string, string> = {};

  readonly attributes: Record<string, string> = {};

  className = "";

  title = "";

  value = "";

  parentElement: FakeElement | null = null;

  private ownText = "";

  private readonly listeners = new Map<string, Listener[]>();

  constructor(
    readonly tagName: string,
    readonly ownerDocument: FakeDocument,
  ) {}

  get textContent(): string {
    return this.ownText + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value: string) {
    this.ownText = String(value);
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
  }

  append(...nodes: FakeElement[]): void {
    for (const node of nodes) {
      node.parentElement = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes: FakeElement[]): void {
    this.ownText = "";
    for (const child of this.children) {
      child.parentElement = null;
    }
    this.children.length = 0;
    this.append(...nodes);
  }

  replaceWith(node: FakeElement): void {
    const parent = this.parentElement;
    if (parent === null) {
      return;
    }
    const index = parent.children.indexOf(this);
    if (index < 0) {
      return;
    }
    node.parentElement = parent;
    parent.children[index] = node;
    this.parentElement = null;
  }

  remove(): void {
    const parent = this.parentElement;
    if (parent === null) {
      return;
    }
    const index = parent.children.indexOf(this);
    if (index >= 0) {
      parent.children.splice(index, 1);
    }
    this.parentElement = null;
  }

  setAttribute(name: string, value: string): void {
    this.attributes[name] = String(value);
  }

  getAttribute(name: string): string | null {
    return this.attributes[name] ?? null;
  }

  addEventListener(type: string, listener: Listener): void {
    const listeners = this.listeners.get(type);
    if (listeners === undefined) {
      this.listeners.set(type, [listener]);
      return;
    }
    listeners.push(listener);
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

function chips(root: FakeElement): FakeElement[] {
  return byClass(root, "attachment-chip");
}

function inputOf(root: FakeElement): FakeElement {
  const input = descendants(root).find((node) => node.tagName === "TEXTAREA");
  if (input === undefined) {
    throw new Error("composer text field is missing");
  }
  return input;
}

function pngFile(name: string, type = "image/png", size = 8): File {
  return {
    name,
    type,
    size,
    arrayBuffer: async (): Promise<ArrayBuffer> => new ArrayBuffer(size),
  } as unknown as File;
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
  readonly reject: (reason: unknown) => void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

interface UploadCall {
  readonly blob: Blob;
  readonly sessionId: string | undefined;
}

class FakeUploader {
  readonly calls: UploadCall[] = [];

  constructor(
    private readonly handler: (
      blob: Blob,
      sessionId: string | undefined,
    ) => Promise<unknown> | unknown,
  ) {}

  upload(blob: Blob, sessionId?: string): Promise<unknown> | unknown {
    this.calls.push({ blob, sessionId });
    return this.handler(blob, sessionId);
  }
}

const VALID_RECEIPT: AttachmentReceipt = Object.freeze({
  attachment_id: "att_confirmed",
  width: 640,
  height: 480,
  size_bytes: 1_234,
});

describe("W17 PNG attachment through the daemon receipt", () => {
  it("waits for the upload and renders a chip only from the confirmed receipt", async () => {
    const root = rootElement();
    const pending = deferred<unknown>();
    const uploader = new FakeUploader(() => pending.promise);
    const view = new ComposerView(asRoot(root), { attachments: uploader });
    view.text = "Черновик ответа";

    const attaching = view.attach(pngFile("screen.png"), "session-A");

    // Nothing is optimistic: no chip before the daemon answers.
    expect(chips(root)).toHaveLength(0);
    expect(uploader.calls).toHaveLength(1);
    expect(uploader.calls[0]!.sessionId).toBe("session-A");
    expect((uploader.calls[0]!.blob as File).name).toBe("screen.png");
    expect(uploader.calls[0]!.blob.type).toBe("image/png");

    pending.resolve(VALID_RECEIPT);
    await attaching;

    const rendered = chips(root);
    expect(rendered).toHaveLength(1);
    expect(rendered[0]!.dataset.attachmentId).toBe("att_confirmed");
    expect(rendered[0]!.dataset.sessionId).toBe("session-A");
    expect(rendered[0]!.dataset.width).toBe("640");
    expect(rendered[0]!.dataset.height).toBe("480");
    expect(rendered[0]!.dataset.sizeBytes).toBe("1234");
    expect(rendered[0]!.dataset.contentType).toBe("image/png");
    expect(rendered[0]!.textContent).toContain("att_confirmed");

    expect(view.attachmentIds).toEqual(["att_confirmed"]);
    expect(view.lastError).toBeNull();
    expect(view.text).toBe("Черновик ответа");
    expect(inputOf(root).value).toBe("Черновик ответа");
    expect(root.dataset.attachments).toBe("1");
  });

  it("keeps only the valid chip when one PNG is refused by the server", async () => {
    const root = rootElement();
    const uploader = new FakeUploader((blob) => {
      const file = blob as File;
      if (file.name === "bad.png") {
        throw new Error("invalid_png: bad_crc");
      }
      return VALID_RECEIPT;
    });
    const view = new ComposerView(asRoot(root), { attachments: uploader });
    view.text = "Не потеряй меня";

    await view.attach(pngFile("good.png"), "session-B");
    await view.attach(pngFile("bad.png"), "session-B");

    const rendered = chips(root);
    expect(rendered).toHaveLength(1);
    expect(rendered[0]!.dataset.attachmentId).toBe("att_confirmed");
    expect(view.attachmentIds).toEqual(["att_confirmed"]);
    expect(view.text).toBe("Не потеряй меня");
    expect(inputOf(root).value).toBe("Не потеряй меня");
    expect(view.lastError?.reason).toBe("upload-failed");
    expect(view.lastError?.message).toContain("bad_crc");
    expect(uploader.calls).toHaveLength(2);
    expect((uploader.calls[1]!.blob as File).type).toBe("image/png");
    expect(root.dataset.attachments).toBe("1");
  });

  it("does not let a late old-session receipt or refusal land in the new session", async () => {
    const root = rootElement();
    const oldUpload = deferred<unknown>();
    const oldFailure = deferred<unknown>();
    const uploader = new FakeUploader((blob) => {
      const name = (blob as File).name;
      return name === "old-error.png" ? oldFailure.promise : oldUpload.promise;
    });
    const view = new ComposerView(asRoot(root), { attachments: uploader });
    view.text = "Новая сессия";

    const oldAttach = view.attach(pngFile("old.png"), "old-session");
    const oldErrorAttach = view.attach(
      pngFile("old-error.png"),
      "old-session",
    );
    view.setSession("new-session");
    view.renderAttachment(VALID_RECEIPT, "new-session");
    expect(chips(root)).toHaveLength(1);

    oldUpload.resolve(VALID_RECEIPT);
    oldFailure.reject(new Error("late refusal"));
    await Promise.all([oldAttach, oldErrorAttach]);

    const rendered = chips(root);
    expect(rendered).toHaveLength(1);
    expect(rendered[0]!.dataset.sessionId).toBe("new-session");
    expect(view.sessionId).toBe("new-session");
    expect(view.attachmentIds).toEqual(["att_confirmed"]);
    expect(view.lastError).toBeNull();
    expect(view.text).toBe("Новая сессия");
    expect(inputOf(root).value).toBe("Новая сессия");
  });

  it("refuses a non-PNG before I/O and keeps the composer unchanged", async () => {
    const root = rootElement();
    const uploader = new FakeUploader(() => VALID_RECEIPT);
    const view = new ComposerView(asRoot(root), { attachments: uploader });
    view.text = "Текст остаётся";

    await view.attach(pngFile("photo.jpg", "image/jpeg"), "session-C");

    expect(uploader.calls).toHaveLength(0);
    expect(chips(root)).toHaveLength(0);
    expect(view.lastError?.reason).toBe("unsupported-mime");
    expect(view.text).toBe("Текст остаётся");
    expect(inputOf(root).value).toBe("Текст остаётся");
  });

  it("renders the module entry point from the actual response for its session", () => {
    const root = rootElement();

    const chip = renderAttachment(
      VALID_RECEIPT,
      asRoot(root),
      "session-D",
    );

    expect(chip).not.toBeNull();
    expect(chips(root)).toHaveLength(1);
    expect(chip!.dataset.attachmentId).toBe("att_confirmed");
    expect(chip!.dataset.sessionId).toBe("session-D");
    expect(chip!.textContent).toContain("640×480");
  });
});
