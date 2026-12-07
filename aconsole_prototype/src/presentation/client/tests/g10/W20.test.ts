import { describe, expect, it } from "vitest";

import {
  CheckpointPresenter,
  CONFIRM_TOKEN_INVALID_CODE,
  MERGE_PREVIEW_STALE_CODE,
  type CheckpointPreviewSource,
  type ConfirmTokenSource,
  type NormalizedCheckpointPreview,
  type RestoreConfirmation,
} from "../../src/presenters/checkpoint_presenter";
import { DiffView } from "../../src/views/diff_view";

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

const CHECKPOINT = "cp_w20";
const REF = "refs/aconsole/checkpoints/cp_w20";

function diffText(version: number): string {
  return [
    "diff --git a/src/a.ts b/src/a.ts",
    "--- a/src/a.ts",
    "+++ b/src/a.ts",
    "@@ -1 +1 @@",
    "-checkpoint value",
    version === 1 ? "+preview one" : "+refreshed after stale",
  ].join("\n");
}

class FakePreviewSource implements CheckpointPreviewSource {
  readonly calls: string[] = [];

  version = 1;

  otherCheckpointId: string | null = null;

  async get(checkpointId: string): Promise<unknown> {
    this.calls.push(checkpointId);
    return {
      preview_id: `prev_${this.calls.length}`,
      checkpoint_id: this.otherCheckpointId ?? checkpointId,
      checkpoint_ref: REF,
      diff: diffText(this.version),
      paths: ["src/a.ts"],
    };
  }
}

class FakeConfirmation implements RestoreConfirmation {
  readonly calls: NormalizedCheckpointPreview[] = [];

  private readonly answers: boolean[] = [];

  answer(value: boolean): void {
    this.answers.push(value);
  }

  async confirm(preview: NormalizedCheckpointPreview): Promise<boolean> {
    this.calls.push(preview);
    return this.answers.shift() ?? false;
  }
}

class FakeTokens implements ConfirmTokenSource {
  readonly calls: string[] = [];

  private counter = 0;

  async issue(previewId: string): Promise<unknown> {
    this.calls.push(previewId);
    this.counter += 1;
    return `tok_${this.counter}_${previewId}`;
  }
}

class FakeRestore {
  readonly calls: { readonly previewId: string; readonly tokenId: string }[] = [];

  readonly used = new Set<string>();

  treeVersion = 0;

  staleOnce = false;

  constructor(private readonly previews: FakePreviewSource) {}

  async restoreCheckpoint(
    previewId: string,
    tokenId: string,
  ): Promise<unknown> {
    this.calls.push({ previewId, tokenId });
    if (!tokenId.endsWith(previewId)) {
      throw rpcError(CONFIRM_TOKEN_INVALID_CODE, "Confirmation token is foreign");
    }
    if (this.used.has(tokenId)) {
      throw rpcError(CONFIRM_TOKEN_INVALID_CODE, "Confirmation token was already used");
    }
    if (this.staleOnce) {
      this.staleOnce = false;
      this.previews.version = 2;
      throw rpcError(
        MERGE_PREVIEW_STALE_CODE,
        "Worktree changed after restore preview",
      );
    }
    this.used.add(tokenId);
    this.treeVersion += 1;
    return {
      status: "succeeded",
      operation_id: `op_${this.calls.length}`,
      backup_ref: `refs/aconsole/safety/${this.calls.length}`,
    };
  }
}

function rpcError(code: number, message: string): Readonly<Record<string, unknown>> {
  return {
    code,
    message,
    data: {
      category: "validation",
      details: { reason: code === MERGE_PREVIEW_STALE_CODE ? "stale" : "reused" },
    },
  };
}

function setup(): {
  readonly root: FakeElement;
  readonly view: DiffView;
  readonly previews: FakePreviewSource;
  readonly confirmation: FakeConfirmation;
  readonly tokens: FakeTokens;
  readonly restore: FakeRestore;
  readonly presenter: CheckpointPresenter;
} {
  const root = rootElement();
  const view = new DiffView(asRoot(root));
  const previews = new FakePreviewSource();
  const confirmation = new FakeConfirmation();
  const tokens = new FakeTokens();
  const restore = new FakeRestore(previews);
  const presenter = new CheckpointPresenter({
    previews,
    confirmation,
    tokens,
    restore: restore.restoreCheckpoint.bind(restore),
    diff: view,
  });
  const selection = view.select(CHECKPOINT, REF);
  expect(view.showDiff(selection, {
    checkpoint_id: CHECKPOINT,
    checkpoint_ref: REF,
    diff: diffText(1),
  })).toBe(true);
  return { root, view, previews, confirmation, tokens, restore, presenter };
}

describe("W20 confirmed checkpoint restore", () => {
  it("does not mutate the tree on cancel and sends only the bound token on confirm", async () => {
    const { root, view, previews, confirmation, tokens, restore, presenter } =
      setup();

    confirmation.answer(false);
    const cancelled = await presenter.confirmAndRestore(CHECKPOINT);

    expect(cancelled).toMatchObject({
      status: "cancelled",
      checkpointId: CHECKPOINT,
      previewId: "prev_1",
      reason: "user-cancelled",
    });
    expect(cancelled.tokenId).toBeNull();
    expect(confirmation.calls).toHaveLength(1);
    expect(confirmation.calls[0]!.diff).toContain("+preview one");
    expect(tokens.calls).toEqual([]);
    expect(restore.calls).toEqual([]);
    expect(restore.treeVersion).toBe(0);
    expect(presenter.completed).toBe(false);
    expect(view.diff).toContain("+preview one");

    confirmation.answer(true);
    const done = await presenter.confirmAndRestore(CHECKPOINT);

    expect(done).toMatchObject({
      status: "succeeded",
      checkpointId: CHECKPOINT,
      previewId: "prev_2",
      operationId: "op_1",
      backupRef: "refs/aconsole/safety/1",
    });
    expect(done.tokenId).toBe("tok_1_prev_2");
    expect(previews.calls).toEqual([CHECKPOINT, CHECKPOINT]);
    expect(confirmation.calls[1]!.previewId).toBe("prev_2");
    expect(tokens.calls).toEqual(["prev_2"]);
    expect(restore.calls).toEqual([
      { previewId: "prev_2", tokenId: "tok_1_prev_2" },
    ]);
    expect(Object.keys(restore.calls[0]!)).toEqual(["previewId", "tokenId"]);
    expect(restore.calls[0]!.previewId).not.toContain(REF);
    expect(restore.treeVersion).toBe(1);
    expect(presenter.completed).toBe(true);
    expect(view.diff).toContain("+preview one");
    expect(root.textContent).toContain(CHECKPOINT);
  });

  it("refreshes the diff after stale and requires a new preview and confirmation", async () => {
    const { root, previews, confirmation, tokens, restore, presenter } = setup();
    restore.staleOnce = true;
    confirmation.answer(true);

    const stale = await presenter.confirmAndRestore(CHECKPOINT);

    expect(stale).toMatchObject({
      status: "stale",
      checkpointId: CHECKPOINT,
      previewId: "prev_1",
      tokenId: "tok_1_prev_1",
      reason: "stale-preview",
      requiresConfirmation: true,
    });
    expect(restore.treeVersion).toBe(0);
    expect(restore.calls).toHaveLength(1);
    expect(previews.calls).toEqual([CHECKPOINT, CHECKPOINT]);
    expect(tokens.calls).toEqual(["prev_1"]);
    expect(presenter.completed).toBe(false);
    expect(presenter.lastOutcome?.status).toBe("stale");
    expect(root.textContent).toContain("+refreshed after stale");
    expect(root.textContent).not.toContain("+preview one");

    confirmation.answer(true);
    const done = await presenter.confirmAndRestore(CHECKPOINT);

    expect(done).toMatchObject({
      status: "succeeded",
      checkpointId: CHECKPOINT,
      previewId: "prev_3",
      tokenId: "tok_2_prev_3",
    });
    expect(done.previewId).not.toBe(stale.previewId);
    expect(done.tokenId).not.toBe(stale.tokenId);
    expect(previews.calls).toEqual([CHECKPOINT, CHECKPOINT, CHECKPOINT]);
    expect(confirmation.calls).toHaveLength(2);
    expect(tokens.calls).toEqual(["prev_1", "prev_3"]);
    expect(restore.calls).toEqual([
      { previewId: "prev_1", tokenId: "tok_1_prev_1" },
      { previewId: "prev_3", tokenId: "tok_2_prev_3" },
    ]);
    expect(restore.treeVersion).toBe(1);
    expect(root.textContent).toContain("+refreshed after stale");
  });

  it("rejects reused and foreign tokens without changing the tree", async () => {
    const { previews, confirmation, restore, presenter } = setup();
    confirmation.answer(true);
    const done = await presenter.confirmAndRestore(CHECKPOINT);
    expect(done.status).toBe("succeeded");
    expect(restore.treeVersion).toBe(1);

    const reused = await presenter.restoreCheckpoint(
      done.previewId!,
      done.tokenId!,
    );

    expect(reused).toMatchObject({
      status: "rejected",
      checkpointId: CHECKPOINT,
      previewId: "prev_1",
      tokenId: "tok_1_prev_1",
      reason: "token-invalid",
      requiresConfirmation: true,
    });
    expect(restore.treeVersion).toBe(1);
    expect(presenter.completed).toBe(false);

    const foreign = await presenter.restoreCheckpoint(
      done.previewId!,
      "tok_foreign_preview",
    );

    expect(foreign.status).toBe("rejected");
    expect(foreign.reason).toBe("token-invalid");
    expect(restore.treeVersion).toBe(1);
    expect(previews.calls).toHaveLength(1);
  });

  it("refuses a mismatched preview before confirmation or apply", async () => {
    const { root, previews, confirmation, tokens, restore, presenter } = setup();
    previews.otherCheckpointId = "cp_other";

    const refused = await presenter.confirmAndRestore(CHECKPOINT);

    expect(refused).toMatchObject({
      status: "rejected",
      checkpointId: CHECKPOINT,
      reason: "preview-mismatch",
    });
    expect(confirmation.calls).toEqual([]);
    expect(tokens.calls).toEqual([]);
    expect(restore.calls).toEqual([]);
    expect(restore.treeVersion).toBe(0);
    expect(root.textContent).toContain("+preview one");
  });
});
