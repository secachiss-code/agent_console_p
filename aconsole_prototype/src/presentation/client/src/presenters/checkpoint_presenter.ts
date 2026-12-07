/**
 * Confirmed checkpoint restore from the Diff panel.
 *
 * The presenter never builds a restore plan and never sends a checkpoint ref,
 * OID, HEAD, index digest, or worktree digest to the apply call. It loads the
 * server-issued preview for the checkpoint selected in W11, shows the preview
 * diff, asks the user, and only after a positive answer requests the one-shot
 * token. Apply receives exactly `(previewId, tokenId)`; the server binds both
 * to the scoped checkpoint and to the stamp it captured.
 *
 * Cancelling therefore performs no Git mutation: neither the token source nor
 * the apply port is called. A stale preview refreshes the Diff panel and ends
 * the gesture; a retry starts from another server-issued preview and another
 * confirmation. A terminal outcome is recorded only after apply returns, so a
 * stale refusal can never leave the UI claiming a completed rollback.
 */

import type { CheckpointDiff, DiffSelection } from "../views/diff_view";

/** AIP-193 code of a preview whose checkpoint or worktree stamp changed. */
export const MERGE_PREVIEW_STALE_CODE = 2006;

/** AIP-193 code of an unknown, foreign, expired, or already consumed token. */
export const CONFIRM_TOKEN_INVALID_CODE = 3003;

/** AIP-193 code returned when a preview belongs to another session scope. */
export const SCOPE_VIOLATION_CODE = 4004;

export type RestoreStatus =
  | "succeeded"
  | "cancelled"
  | "stale"
  | "rejected"
  | "failed"
  | "outcome_unknown";

/**
 * One completed restore gesture.
 *
 * `checkpointId`, `previewId`, and `tokenId` are evidence for the card and the
 * audit panel. They are not sent together to apply: the only apply arguments
 * are the preview and token ids.
 */
export interface RestoreOutcome {
  readonly status: RestoreStatus;
  readonly checkpointId: string | null;
  readonly previewId: string | null;
  readonly tokenId: string | null;
  readonly operationId: string | null;
  readonly backupRef: string | null;
  readonly reason: string | null;
  readonly message: string | null;
  readonly requiresConfirmation: boolean;
  readonly error: unknown;
}

/**
 * Server-issued preview. The stamp fields are intentionally opaque here:
 * S09 keeps HEAD/index/worktree digests server-side and the browser only
 * carries the preview id through the consent flow.
 */
export interface CheckpointPreview {
  readonly previewId?: string;
  readonly preview_id?: string;
  readonly id?: string;
  readonly checkpointId?: string;
  readonly checkpoint_id?: string;
  readonly checkpointRef?: string;
  readonly checkpoint_ref?: string;
  readonly ref?: string;
  readonly diff?: string;
  readonly patch?: string;
  readonly unified_diff?: string;
  readonly unifiedDiff?: string;
  readonly paths?: readonly string[];
  readonly files?: readonly string[];
  readonly changed_paths?: readonly string[];
  readonly changedPaths?: readonly string[];
  readonly preview?: unknown;
}

export interface NormalizedCheckpointPreview {
  readonly previewId: string;
  readonly checkpointId: string;
  readonly checkpointRef: string;
  readonly diff: string;
  readonly paths: readonly string[];
  readonly raw: unknown;
}

/** The server-side preview lookup, scoped by the authenticated session. */
export interface CheckpointPreviewSource {
  get(checkpointId: string): Promise<unknown>;
}

/** The confirmation dialog. It must resolve false for every cancel path. */
export interface RestoreConfirmation {
  confirm(preview: NormalizedCheckpointPreview): Promise<boolean>;
}

/**
 * The one-shot confirmation token source.
 *
 * The call happens only after `RestoreConfirmation.confirm` resolves true.
 * The returned token is bound by the server to the preview and session.
 */
export interface ConfirmTokenSource {
  issue(previewId: string): Promise<unknown>;
}

/** S09 apply boundary. It accepts the preview id and token id, nothing else. */
export type RestoreApply = (
  previewId: string,
  tokenId: string,
) => Promise<unknown>;

/**
 * The part of W11's `DiffView` used here. Keeping it structural lets the shell
 * pass the real panel and the test pass the same real panel without a browser.
 */
export interface CheckpointDiffView {
  readonly selectedCheckpointId: string | null;
  select(checkpointId: string, ref?: string | null): DiffSelection;
  showDiff(selection: DiffSelection, response: CheckpointDiff): boolean;
}

export interface CheckpointPresenterDependencies {
  readonly previews: CheckpointPreviewSource;
  readonly confirmation: RestoreConfirmation;
  readonly tokens: ConfirmTokenSource;
  readonly restore: RestoreApply;
  readonly diff?: CheckpointDiffView | null;
}

type LoadedPreview =
  | { readonly preview: NormalizedCheckpointPreview }
  | { readonly reason: string; readonly message: string; readonly error: unknown };

/**
 * Drive the confirmed restore from a checkpoint selected in Diff.
 *
 * One pending gesture per checkpoint is shared, so a double click cannot mint
 * two previews, two tokens, or two applies. Different checkpoints have
 * independent gestures; a late gesture is ignored before token issuance and
 * again before apply.
 */
export class CheckpointPresenter {
  private readonly previews: CheckpointPreviewSource;

  private readonly confirmation: RestoreConfirmation;

  private readonly tokens: ConfirmTokenSource;

  private readonly restore: RestoreApply;

  private readonly diff: CheckpointDiffView | null;

  private readonly gestures = new Map<string, Promise<RestoreOutcome>>();

  private previewContext: {
    readonly previewId: string;
    readonly checkpointId: string;
  } | null = null;

  private generation = 0;

  private outcomeValue: RestoreOutcome | null = null;

  private errorValue: unknown = null;

  constructor(dependencies: CheckpointPresenterDependencies) {
    this.previews = dependencies.previews;
    this.confirmation = dependencies.confirmation;
    this.tokens = dependencies.tokens;
    this.restore = dependencies.restore;
    this.diff = dependencies.diff ?? null;
  }

  /** True while at least one restore gesture waits for its answer. */
  get pending(): boolean {
    return this.gestures.size > 0;
  }

  get pendingCount(): number {
    return this.gestures.size;
  }

  /** The last completed gesture, or null. */
  get lastOutcome(): RestoreOutcome | null {
    return this.outcomeValue;
  }

  /** True only after the server explicitly reported a successful apply. */
  get completed(): boolean {
    return this.outcomeValue?.status === "succeeded";
  }

  /** The last thrown or structured error, or null. */
  get lastError(): unknown {
    return this.errorValue;
  }

  isPending(checkpointId?: string): boolean {
    return checkpointId === undefined
      ? this.pending
      : this.gestures.has(checkpointId);
  }

  /**
   * Load a server-issued preview for `checkpointId`, show it in Diff, confirm,
   * obtain a token, and apply it through S09.
   *
   * A cancel resolves with `status: "cancelled"` and never calls the token or
   * apply ports. A server stale refusal refreshes the Diff panel and resolves
   * with `status: "stale"`; the next call always starts with a new preview and
   * a new confirmation.
   */
  confirmAndRestore(checkpointId: string): Promise<RestoreOutcome> {
    const safeId = requiredId(checkpointId, "checkpointId");
    const existing = this.gestures.get(safeId);
    if (existing !== undefined) {
      return existing;
    }

    this.errorValue = null;
    this.outcomeValue = null;
    const generation = ++this.generation;
    const task = this.runGesture(safeId, generation);
    this.gestures.set(safeId, task);
    const cleanup = (): void => {
      if (this.gestures.get(safeId) === task) {
        this.gestures.delete(safeId);
      }
    };
    void task.then(cleanup, cleanup);
    return task;
  }

  /**
   * Apply one already confirmed preview.
   *
   * This is the typed S09 boundary exposed for callers that own their own
   * consent UI. It deliberately takes no checkpoint identity, ref, stamp, or
   * scope: the server resolves all of those from the scoped preview id and
   * checks the token binding again.
   */
  async restoreCheckpoint(
    previewId: string,
    tokenId: string,
  ): Promise<RestoreOutcome> {
    const safePreviewId = requiredId(previewId, "previewId");
    const safeTokenId = requiredId(tokenId, "tokenId");
    const checkpointId =
      this.previewContext?.previewId === safePreviewId
        ? this.previewContext.checkpointId
        : null;
    try {
      const result = await this.restore(safePreviewId, safeTokenId);
      return this.finish(
        outcomeFromResult(result, checkpointId, safePreviewId, safeTokenId),
      );
    } catch (error) {
      return this.finish(
        outcomeFromError(error, checkpointId, safePreviewId, safeTokenId),
      );
    }
  }

  private async runGesture(
    checkpointId: string,
    generation: number,
  ): Promise<RestoreOutcome> {
    const loaded = await this.loadPreview(checkpointId);
    if ("reason" in loaded) {
      return this.finish(
        outcome("rejected", {
          checkpointId,
          reason: loaded.reason,
          message: loaded.message,
          error: loaded.error,
        }),
      );
    }
    const preview = loaded.preview;
    if (!this.showPreview(preview) || !this.isCurrent(generation)) {
      return this.finish(
        outcome("cancelled", {
          checkpointId,
          previewId: preview.previewId,
          reason: "selection-changed",
          message: "Another checkpoint replaced the selected diff",
        }),
      );
    }

    let confirmed: boolean;
    try {
      confirmed = await this.confirmation.confirm(preview);
    } catch (error) {
      this.errorValue = error;
      return this.finish(
        outcome("failed", {
          checkpointId,
          previewId: preview.previewId,
          reason: "confirmation-failed",
          message: messageFrom(error, "Restore confirmation failed"),
          error,
        }),
      );
    }
    if (confirmed !== true) {
      return this.finish(
        outcome("cancelled", {
          checkpointId,
          previewId: preview.previewId,
          reason: "user-cancelled",
          message: "Restore was not confirmed",
        }),
      );
    }
    if (!this.isCurrent(generation)) {
      return this.finish(
        outcome("cancelled", {
          checkpointId,
          previewId: preview.previewId,
          reason: "superseded",
          message: "A newer checkpoint gesture replaced this confirmation",
        }),
      );
    }

    let tokenId: string | null;
    try {
      tokenId = normalizeToken(await this.tokens.issue(preview.previewId));
    } catch (error) {
      this.errorValue = error;
      return this.finish(
        outcome("rejected", {
          checkpointId,
          previewId: preview.previewId,
          reason: "token-unavailable",
          message: messageFrom(error, "Restore token was not issued"),
          error,
        }),
      );
    }
    if (tokenId === null) {
      return this.finish(
        outcome("rejected", {
          checkpointId,
          previewId: preview.previewId,
          reason: "token-unavailable",
          message: "Restore token was not issued",
        }),
      );
    }
    if (!this.isCurrent(generation)) {
      return this.finish(
        outcome("cancelled", {
          checkpointId,
          previewId: preview.previewId,
          tokenId,
          reason: "superseded",
          message: "A newer checkpoint gesture replaced this confirmation",
        }),
      );
    }

    const applied = await this.restoreCheckpoint(preview.previewId, tokenId);
    if (applied.status !== "stale") {
      return applied;
    }

    if (this.isCurrent(generation)) {
      const refreshed = await this.loadPreview(checkpointId);
      if ("preview" in refreshed) {
        this.showPreview(refreshed.preview);
      } else {
        this.errorValue = refreshed.error;
      }
    }
    const stale: RestoreOutcome = {
      ...applied,
      checkpointId,
      previewId: preview.previewId,
      tokenId,
      reason: applied.reason ?? "stale-preview",
      message:
        applied.message ??
        "Preview changed; review the refreshed diff and confirm again",
      requiresConfirmation: true,
    };
    return this.finish(stale);
  }

  private async loadPreview(checkpointId: string): Promise<LoadedPreview> {
    let raw: unknown;
    try {
      raw = await this.previews.get(checkpointId);
    } catch (error) {
      this.errorValue = error;
      return {
        reason: "preview-unavailable",
        message: messageFrom(error, "Checkpoint preview is unavailable"),
        error,
      };
    }

    const preview = normalizeCheckpointPreview(raw);
    if (preview === null) {
      return {
        reason: "invalid-preview",
        message: "Checkpoint preview is missing its id, ref, or diff",
        error: null,
      };
    }
    if (preview.checkpointId !== checkpointId) {
      return {
        reason: "preview-mismatch",
        message: "Checkpoint preview belongs to another checkpoint",
        error: null,
      };
    }
    this.previewContext = {
      previewId: preview.previewId,
      checkpointId: preview.checkpointId,
    };
    return { preview };
  }

  private showPreview(preview: NormalizedCheckpointPreview): boolean {
    if (this.diff === null) {
      return true;
    }
    const selected = this.diff.selectedCheckpointId;
    if (selected !== null && selected !== preview.checkpointId) {
      return false;
    }
    const selection = this.diff.select(
      preview.checkpointId,
      preview.checkpointRef,
    );
    return this.diff.showDiff(selection, {
      checkpoint_id: preview.checkpointId,
      checkpoint_ref: preview.checkpointRef,
      diff: preview.diff,
      paths: preview.paths,
    });
  }

  private isCurrent(generation: number): boolean {
    return this.generation === generation;
  }

  private finish(outcomeValue: RestoreOutcome): RestoreOutcome {
    this.outcomeValue = outcomeValue;
    if (outcomeValue.error !== null) {
      this.errorValue = outcomeValue.error;
    }
    return outcomeValue;
  }
}

/**
 * Normalize a server preview without interpreting its stamp.
 *
 * Both snake_case and camelCase spellings are accepted because the RPC
 * decoder and synthetic fixtures use both. The exact checkpoint ref is kept
 * as an opaque value and handed to W11; it is never forwarded to apply.
 */
export function normalizeCheckpointPreview(
  value: unknown,
): NormalizedCheckpointPreview | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const nested = asRecord(root["preview"]);
  const record: Readonly<Record<string, unknown>> =
    nested === null ? root : { ...nested, ...root };
  const previewId = firstText(record, ["previewId", "preview_id", "id"]);
  const checkpointId = firstText(record, ["checkpointId", "checkpoint_id"]);
  const checkpointRef = firstText(record, ["checkpointRef", "checkpoint_ref", "ref"]);
  const diff = firstString(record, [
    "diff",
    "patch",
    "unified_diff",
    "unifiedDiff",
  ]);
  if (previewId === null || checkpointId === null || checkpointRef === null || diff === null) {
    return null;
  }
  return {
    previewId,
    checkpointId,
    checkpointRef,
    diff,
    paths: stringList(
      record["paths"] ?? record["files"] ?? record["changed_paths"] ?? record["changedPaths"],
    ),
    raw: value,
  };
}

function outcome(
  status: RestoreStatus,
  fields: {
    readonly checkpointId?: string | null;
    readonly previewId?: string | null;
    readonly tokenId?: string | null;
    readonly operationId?: string | null;
    readonly backupRef?: string | null;
    readonly reason?: string | null;
    readonly message?: string | null;
    readonly requiresConfirmation?: boolean;
    readonly error?: unknown;
  } = {},
): RestoreOutcome {
  return {
    status,
    checkpointId: fields.checkpointId ?? null,
    previewId: fields.previewId ?? null,
    tokenId: fields.tokenId ?? null,
    operationId: fields.operationId ?? null,
    backupRef: fields.backupRef ?? null,
    reason: fields.reason ?? null,
    message: fields.message ?? null,
    requiresConfirmation: fields.requiresConfirmation ?? false,
    error: fields.error ?? null,
  };
}

function outcomeFromResult(
  value: unknown,
  checkpointId: string | null,
  previewId: string,
  tokenId: string,
): RestoreOutcome {
  const root = asRecord(value);
  if (root === null) {
    return outcome("failed", {
      checkpointId,
      previewId,
      tokenId,
      reason: "invalid-response",
      message: "Restore response is not an object",
    });
  }
  const result = asRecord(root["result"]) ?? root;
  const status = firstText(result, ["status", "state"]);
  const reason = firstText(result, ["reason", "failure"]);
  const message = firstText(result, ["message", "detail"]);
  const operationId = firstText(result, [
    "operationId",
    "operation_id",
    "operation",
  ]);
  const backupRef = firstText(result, ["backupRef", "backup_ref"]);
  const error = result["error"];

  if (status === "succeeded" || status === "success") {
    return outcome("succeeded", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason,
      message,
    });
  }
  if (status === "stale" || status === "merge_preview_stale") {
    return outcome("stale", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason: reason ?? "stale-preview",
      message: message ?? "Restore preview is stale",
      requiresConfirmation: true,
    });
  }
  if (status === "failed") {
    return outcome("failed", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason: reason ?? "apply-failed",
      message,
    });
  }
  if (status === "outcome_unknown") {
    return outcome("outcome_unknown", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason: reason ?? "audit-failed",
      message,
    });
  }
  if (status === "cancelled" || status === "canceled") {
    return outcome("cancelled", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason: reason ?? "user-cancelled",
      message,
    });
  }
  if (status === "rejected" || status === "denied") {
    return outcome("rejected", {
      checkpointId,
      previewId,
      tokenId,
      operationId,
      backupRef,
      reason: reason ?? "rejected",
      message,
      requiresConfirmation: true,
    });
  }

  if (error !== undefined) {
    return outcomeFromError(error, checkpointId, previewId, tokenId);
  }
  if (hasErrorCode(result)) {
    return outcomeFromError(result, checkpointId, previewId, tokenId);
  }
  return outcome("failed", {
    checkpointId,
    previewId,
    tokenId,
    operationId,
    backupRef,
    reason: reason ?? "unconfirmed-outcome",
    message: message ?? "Restore did not report a terminal status",
  });
}

function outcomeFromError(
  error: unknown,
  checkpointId: string | null,
  previewId: string,
  tokenId: string,
): RestoreOutcome {
  const code = errorCode(error);
  const message = messageFrom(error, "Checkpoint restore failed");
  const reason = errorReason(error);
  if (isStaleCode(code) || reason === "stale" || reason === "stale-preview") {
    return outcome("stale", {
      checkpointId,
      previewId,
      tokenId,
      reason: "stale-preview",
      message,
      requiresConfirmation: true,
      error,
    });
  }
  if (isTokenCode(code) || code === SCOPE_VIOLATION_CODE || reason === "scope") {
    return outcome("rejected", {
      checkpointId,
      previewId,
      tokenId,
      reason: isTokenCode(code) ? "token-invalid" : "scope-violation",
      message,
      requiresConfirmation: true,
      error,
    });
  }
  return outcome("failed", {
    checkpointId,
    previewId,
    tokenId,
    reason: "apply-failed",
    message,
    error,
  });
}

function isStaleCode(code: number | string | null): boolean {
  return (
    code === MERGE_PREVIEW_STALE_CODE ||
    code === "MERGE_PREVIEW_STALE" ||
    code === "merge_preview_stale"
  );
}

function isTokenCode(code: number | string | null): boolean {
  return (
    code === CONFIRM_TOKEN_INVALID_CODE ||
    code === "CONFIRM_TOKEN_INVALID" ||
    code === "confirm_token_invalid"
  );
}

function errorCode(value: unknown): number | string | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const data = asRecord(root["data"]);
  const error = asRecord(root["error"]);
  const result = asRecord(root["result"]);
  for (const record of [root, data, error, result]) {
    const code = record?.["code"];
    if (typeof code === "number" && Number.isFinite(code)) {
      return code;
    }
    if (typeof code === "string" && code.length > 0) {
      return code;
    }
  }
  return null;
}

function hasErrorCode(value: Readonly<Record<string, unknown>>): boolean {
  return errorCode(value) !== null;
}

function errorReason(value: unknown): string | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const data = asRecord(root["data"]);
  const details =
    asRecord(data?.["details"]) ??
    asRecord(root["details"]) ??
    null;
  return (
    firstText(details, ["reason"]) ??
    firstText(data, ["reason"]) ??
    firstText(root, ["reason"])
  );
}

function messageFrom(value: unknown, fallback: string): string {
  const root = asRecord(value);
  if (root !== null) {
    const data = asRecord(root["data"]);
    return (
      firstText(root, ["message", "detail"]) ??
      firstText(data, ["message", "detail"]) ??
      fallback
    );
  }
  return typeof value === "string" && value.length > 0 ? value : fallback;
}

function normalizeToken(value: unknown): string | null {
  if (typeof value === "string") {
    return value.length > 0 ? value : null;
  }
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const nested = asRecord(root["result"]);
  const resultToken =
    typeof root["result"] === "string" ? root["result"] : null;
  return (
    firstText(root, ["tokenId", "token_id", "token", "id"]) ??
    resultToken ??
    firstText(nested, ["tokenId", "token_id", "token", "id"])
  );
}

function stringList(value: unknown): readonly string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(
    (item): item is string => typeof item === "string" && item.length > 0,
  );
}

function firstString(
  value: Readonly<Record<string, unknown>>,
  names: readonly string[],
): string | null {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "string") {
      return field;
    }
  }
  return null;
}

function firstText(
  value: Readonly<Record<string, unknown>> | null,
  names: readonly string[],
): string | null {
  if (value === null) {
    return null;
  }
  for (const name of names) {
    const field = value[name];
    if (typeof field === "string" && field.length > 0) {
      return field;
    }
  }
  return null;
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function requiredId(value: string, field: string): string {
  if (
    typeof value !== "string" ||
    value.length === 0 ||
    value.includes("\x00")
  ) {
    throw new TypeError(`${field} must be a non-empty string`);
  }
  return value;
}
