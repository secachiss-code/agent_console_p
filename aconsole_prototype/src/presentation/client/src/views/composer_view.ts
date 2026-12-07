/**
 * Composer attachments: publish a PNG only after the daemon's receipt.
 *
 * The browser never creates an attachment id and never previews a chip from
 * a local file. `attach` sends the original file to the W17 upload endpoint,
 * which validates it with the W16 PNG policy (8 MiB, 32 MP, CRCs and IHDR)
 * before anything is stored. A chip is rendered from the actual HTTP receipt,
 * not from the file name or a client-side guess.
 *
 * Every upload captures the active session id and its monotonic generation.
 * Switching sessions advances the generation and clears the visible chips, so
 * a slow response for the previous session is ignored when it eventually
 * arrives. A refusal, including a stale response, never clears or rewrites the
 * composer text.
 */

export const COMPOSER_ATTACHMENT_MIME = "image/png";
export const DEFAULT_MAX_ATTACHMENT_BYTES = 8 * 1024 ** 2;
export const DEFAULT_MAX_ATTACHMENT_PIXELS = 32_000_000;

export type ComposerAttachmentRefusalReason =
  | "invalid-file"
  | "invalid-session"
  | "unsupported-mime"
  | "too-large"
  | "invalid-receipt"
  | "session-mismatch"
  | "stale-session"
  | "upload-failed"
  | "no-uploader";

/** A typed refusal; no attachment row or chip exists after this error. */
export class ComposerAttachmentError extends Error {
  readonly reason: ComposerAttachmentRefusalReason;

  readonly details: Readonly<Record<string, unknown>>;

  constructor(
    message: string,
    reason: ComposerAttachmentRefusalReason,
    details: Readonly<Record<string, unknown>> = {},
  ) {
    super(message);
    this.name = "ComposerAttachmentError";
    this.reason = reason;
    this.details = Object.freeze({ kind: "attachment_refused", reason, ...details });
  }
}

/**
 * The HTTP receipt owned by the daemon:
 * `{attachment_id, width, height, size_bytes}`.
 *
 * A string or a `{path}` object is also accepted for a fake/simple uploader,
 * but it is still treated as the server-confirmed reference. The real server
 * adapter returns the fields below and never a local filesystem path.
 */
export interface AttachmentReceipt {
  readonly attachment_id?: string;
  readonly attachmentId?: string;
  readonly id?: string;
  readonly session_id?: string;
  readonly sessionId?: string;
  readonly width?: number;
  readonly height?: number;
  readonly size_bytes?: number;
  readonly sizeBytes?: number;
  readonly content_type?: string;
  readonly contentType?: string;
  readonly path?: string;
  readonly verified_path?: string;
  readonly generation?: number;
  readonly session_generation?: number;
  readonly [key: string]: unknown;
}

/** One checked attachment, normalized from the actual response. */
export interface NormalizedAttachment {
  readonly attachmentId: string;
  readonly sessionId: string | null;
  readonly width: number | null;
  readonly height: number | null;
  readonly sizeBytes: number | null;
  readonly contentType: string;
  readonly path: string | null;
  readonly generation: number | null;
  readonly source: unknown;
}

/** The part of an HTTP attachment client that W17 needs. */
export interface AttachmentUploader {
  upload(blob: Blob, sessionId?: string): Promise<unknown> | unknown;
}

export type AttachmentUpload = (
  blob: Blob,
  sessionId: string,
) => Promise<unknown> | unknown;

export type AttachmentSink = AttachmentUploader | AttachmentUpload;

export interface ComposerViewOptions {
  readonly root?: HTMLElement | null;
  readonly document?: Document | null;
  readonly attachments?: AttachmentSink | null;
  readonly attachmentSink?: AttachmentSink | null;
  readonly upload?: AttachmentUpload | null;
  readonly uploader?: AttachmentSink | null;
  readonly transport?: AttachmentSink | null;
  readonly attachmentsRoot?: HTMLElement | null;
  readonly attachmentRoot?: HTMLElement | null;
  readonly input?: HTMLElement | null;
  readonly textInput?: HTMLElement | null;
  readonly initialText?: string;
  readonly maxBytes?: number;
  readonly maxPixels?: number;
  readonly onError?: (error: ComposerAttachmentError) => void;
  readonly onAttachment?: (attachment: NormalizedAttachment) => void;
}

export type ComposerOptions = ComposerViewOptions;

/** A token for one activated session generation. */
export interface ComposerSessionToken {
  readonly sessionId: string;
  readonly generation: number;
}

interface NormalizedOptions extends ComposerViewOptions {
  readonly root: HTMLElement;
  readonly document: Document;
}

interface UploadCall {
  (blob: Blob, sessionId: string): Promise<unknown>;
}

interface TextControl extends HTMLElement {
  value?: string;
}

const RECEIPT_CONTAINERS = ["receipt", "attachment", "result"] as const;

/**
 * Validate and normalize a daemon receipt without touching the DOM.
 *
 * Throwing here is important: a malformed response cannot become a chip and
 * therefore cannot be submitted as if the server had accepted the PNG.
 */
export function normalizeAttachmentReceipt(
  source: unknown,
  options: {
    readonly maxBytes?: number;
    readonly maxPixels?: number;
  } = {},
): NormalizedAttachment {
  const maxBytes = positiveLimit(
    options.maxBytes,
    DEFAULT_MAX_ATTACHMENT_BYTES,
  );
  const maxPixels = positiveLimit(
    options.maxPixels,
    DEFAULT_MAX_ATTACHMENT_PIXELS,
  );
  const envelope = recordOf(source);
  if (envelope === null && typeof source !== "string") {
    throw receiptError("Attachment response is not an object");
  }

  let raw: Record<string, unknown> | null = envelope;
  if (envelope !== null) {
    for (const name of RECEIPT_CONTAINERS) {
      const nested = envelope[name];
      if (recordOf(nested) !== null) {
        raw = recordOf(nested);
        break;
      }
    }
    const explicitFailure =
      envelope["ok"] === false ||
      envelope["success"] === false ||
      (envelope["error"] !== undefined &&
        envelope["error"] !== null &&
        envelope["error"] !== false);
    if (explicitFailure) {
      throw receiptError(
        errorText(envelope["error"] ?? envelope["message"]) ??
          "Attachment upload was refused",
        "upload-failed",
      );
    }
    const status = textOf(envelope["status"]);
    if (
      status !== null &&
      /^(error|failed|failure|rejected|refused)$/i.test(status)
    ) {
      throw receiptError(
        errorText(envelope["message"]) ??
          `Attachment upload ended with status ${status}`,
        "upload-failed",
      );
    }
  }

  const id =
    typeof source === "string"
      ? nonEmptyText(source)
      : receiptId(raw);
  if (id === null) {
    throw receiptError(
      "Attachment response has no confirmed attachment id",
      "invalid-receipt",
    );
  }

  const width = positiveInteger(
    raw === null ? undefined : firstValue(raw, [
      "width",
      "image_width",
      "imageWidth",
    ]),
  );
  const height = positiveInteger(
    raw === null ? undefined : firstValue(raw, [
      "height",
      "image_height",
      "imageHeight",
    ]),
  );
  const sizeBytes = nonNegativeInteger(
    raw === null ? undefined : firstValue(raw, [
      "size_bytes",
      "sizeBytes",
      "byte_size",
      "byteSize",
      "bytes",
    ]),
  );
  if (width !== null && height !== null && width * height > maxPixels) {
    throw receiptError(
      `Attachment receipt declares ${width * height} pixels; the limit is ${maxPixels}`,
      "too-large",
      { width, height, max_pixels: maxPixels },
    );
  }
  if (sizeBytes !== null && sizeBytes > maxBytes) {
    throw receiptError(
      `Attachment receipt declares ${sizeBytes} bytes; the limit is ${maxBytes}`,
      "too-large",
      { size_bytes: sizeBytes, max_bytes: maxBytes },
    );
  }

  const contentType =
    textOf(
      raw === null
        ? undefined
        : firstValue(raw, [
            "content_type",
            "contentType",
            "mime",
            "mime_type",
            "mimeType",
          ]),
    ) ?? COMPOSER_ATTACHMENT_MIME;
  if (!isPngMime(contentType)) {
    throw receiptError(
      `Attachment response content type ${contentType} is not ${COMPOSER_ATTACHMENT_MIME}`,
      "invalid-receipt",
    );
  }

  const path =
    textOf(
      raw === null
        ? undefined
        : firstValue(raw, [
            "path",
            "verified_path",
            "verifiedPath",
            "stored_path",
            "storedPath",
            "url",
            "href",
          ]),
    ) ?? (typeof source === "string" ? nonEmptyText(source) : null);
  const sessionId =
    textOf(
      raw === null
        ? undefined
        : firstValue(raw, ["session_id", "sessionId", "session"]),
    ) ??
    textOf(
      envelope === null
        ? undefined
        : firstValue(envelope, ["session_id", "sessionId", "session"]),
    );
  const generation = nonNegativeInteger(
    raw === null
      ? undefined
      : firstValue(raw, [
          "generation",
          "session_generation",
          "sessionGeneration",
        ]),
  );

  return Object.freeze({
    attachmentId: id,
    sessionId,
    width,
    height,
    sizeBytes,
    contentType: COMPOSER_ATTACHMENT_MIME,
    path,
    generation,
    source,
  });
}

/**
 * Render one confirmed receipt into an attachment host.
 *
 * The function accepts either argument order (`(receipt, root)` or
 * `(root, receipt)`) for small callers. Without a root it finds the shell's
 * composer host. It never creates a chip before normalization succeeds.
 */
export function renderAttachment(
  receiptOrRoot: unknown,
  rootOrReceipt?: HTMLElement | unknown | null,
  sessionId: string | null = null,
): HTMLElement | null {
  const root = isElement(receiptOrRoot)
    ? (receiptOrRoot as HTMLElement)
    : isElement(rootOrReceipt)
      ? (rootOrReceipt as HTMLElement)
      : defaultAttachmentRoot();
  const receipt = isElement(receiptOrRoot) ? rootOrReceipt : receiptOrRoot;
  const attachment = normalizeAttachmentReceipt(receipt);
  if (root === null) {
    throw new TypeError("Attachment root is not available");
  }
  if (
    sessionId !== null &&
    attachment.sessionId !== null &&
    attachment.sessionId !== sessionId
  ) {
    throw receiptError(
      `Attachment belongs to session ${attachment.sessionId}, not ${sessionId}`,
      "session-mismatch",
      { expected_session_id: sessionId },
    );
  }
  const host = attachmentHostFor(root);
  const owner = host.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Attachment root must belong to a document");
  }
  const existing = findChip(host, attachment.attachmentId);
  const chip = existing ??
    createAttachmentChip(
      owner,
      attachment,
      sessionId ?? attachment.sessionId,
    );
  applyAttachmentChip(
    chip,
    attachment,
    sessionId ?? attachment.sessionId,
  );
  if (existing === null) {
    host.append(chip);
  }
  markComposerCount(host);
  return chip;
}

/** Interactive composer bound to one root element and an upload sink. */
export class ComposerView {
  private readonly rootValue: HTMLElement;

  private readonly documentValue: Document;

  private uploaderValue: UploadCall | null;

  private attachmentsRootValue: HTMLElement;

  private inputValue: TextControl | null;

  private activeSessionIdValue: string | null = null;

  private sessionGenerationValue = 0;

  private readonly attachmentsById = new Map<string, NormalizedAttachment>();

  private readonly chipsById = new Map<string, HTMLElement>();

  private lastErrorValue: ComposerAttachmentError | null = null;

  private readonly maxBytesValue: number;

  private readonly maxPixelsValue: number;

  private readonly onErrorValue: ((error: ComposerAttachmentError) => void) | null;

  private readonly onAttachmentValue:
    | ((attachment: NormalizedAttachment) => void)
    | null;

  constructor(options: ComposerViewOptions);
  constructor(
    root: HTMLElement,
    options?: ComposerViewOptions | AttachmentSink | null,
  );
  constructor(
    first: ComposerViewOptions | HTMLElement,
    second?: ComposerViewOptions | AttachmentSink | null,
  ) {
    const normalized = normalizeComposerInput(first, second);
    const root = normalized.root;
    const owner = normalized.document;
    this.rootValue = root;
    this.documentValue = owner;
    this.uploaderValue = uploadCallFrom(
      normalized.uploader ?? normalized.attachments,
    );
    this.maxBytesValue = positiveLimit(
      normalized.maxBytes,
      DEFAULT_MAX_ATTACHMENT_BYTES,
    );
    this.maxPixelsValue = positiveLimit(
      normalized.maxPixels,
      DEFAULT_MAX_ATTACHMENT_PIXELS,
    );
    this.onErrorValue = normalized.onError ?? null;
    this.onAttachmentValue = normalized.onAttachment ?? null;

    const explicitInput = normalized.input ?? null;
    this.inputValue = explicitInput;
    if (this.inputValue === null) {
      const found = findTextControl(root);
      if (found !== null) {
        this.inputValue = found;
      } else if (!isTextControl(root)) {
        this.inputValue = createTextControl(owner);
        root.append(this.inputValue);
      } else {
        this.inputValue = root as TextControl;
      }
    }

    const explicitAttachments =
      normalized.attachmentsRoot ?? null;
    this.attachmentsRootValue =
      explicitAttachments ??
      findAttachmentHost(root) ??
      createAttachmentHost(owner, root);
    root.dataset.view = "composer";
    root.dataset.state = "ready";

    const initialText = normalized.initialText;
    if (initialText !== undefined) {
      this.text = initialText;
    }
  }

  /** Root this view owns. */
  get root(): HTMLElement {
    return this.rootValue;
  }

  /** Element that receives attachment chips. */
  get attachmentsRoot(): HTMLElement {
    return this.attachmentsRootValue;
  }

  /** The composer text control, when one exists. */
  get input(): HTMLElement | null {
    return this.inputValue;
  }

  /** Current composer text, read without changing or trimming it. */
  get text(): string {
    const input = this.inputValue;
    if (input !== null) {
      if (typeof input.value === "string") {
        return input.value;
      }
      return input.textContent ?? "";
    }
    return "";
  }

  set text(value: string) {
    const text = String(value);
    const input = this.inputValue;
    if (input !== null) {
      if (typeof input.value === "string") {
        input.value = text;
      } else {
        input.textContent = text;
      }
      return;
    }
  }

  /** Set the composer text without trimming or otherwise rewriting it. */
  setText(value: string): void {
    this.text = value;
  }

  /** Read the composer text. */
  getText(): string {
    return this.text;
  }

  /** Alias used by shell code that calls the composer field a draft. */
  get draft(): string {
    return this.text;
  }

  set draft(value: string) {
    this.text = value;
  }

  /** Active session id, or null before the first attach/select. */
  get sessionId(): string | null {
    return this.activeSessionIdValue;
  }

  /** Monotonic activation generation for the active session. */
  get generation(): number {
    return this.sessionGenerationValue;
  }

  /** The last refusal for the current session; stale errors never set it. */
  get lastError(): ComposerAttachmentError | null {
    return this.lastErrorValue;
  }

  /** Alias for lastError. */
  get error(): ComposerAttachmentError | null {
    return this.lastErrorValue;
  }

  /** Alias for lastError. */
  get lastRefusal(): ComposerAttachmentError | null {
    return this.lastErrorValue;
  }

  /** Confirmed attachments of the current session, in receipt order. */
  get attachments(): readonly NormalizedAttachment[] {
    return [...this.attachmentsById.values()];
  }

  get attachmentIds(): readonly string[] {
    return [...this.attachmentsById.keys()];
  }

  get attachmentCount(): number {
    return this.attachmentsById.size;
  }

  get chips(): readonly HTMLElement[] {
    return [...this.chipsById.values()];
  }

  /** Activate a session; every call starts a new generation. */
  beginSession(sessionId: string): ComposerSessionToken {
    assertSessionId(sessionId);
    this.activeSessionIdValue = sessionId;
    this.sessionGenerationValue += 1;
    this.lastErrorValue = null;
    this.clearAttachments();
    return {
      sessionId,
      generation: this.sessionGenerationValue,
    };
  }

  /** Alias used by selectors: activate a session generation. */
  selectSession(sessionId: string): ComposerSessionToken {
    return this.beginSession(sessionId);
  }

  /** Alias used by shell callers. */
  setSession(sessionId: string): void {
    this.beginSession(sessionId);
  }

  /** Alias for callers that phrase it as switching the composer target. */
  switchSession(sessionId: string): ComposerSessionToken {
    return this.beginSession(sessionId);
  }

  /** Replace the upload sink; null keeps the current sink. */
  setAttachments(sink: AttachmentSink | null): void {
    if (sink === null) {
      return;
    }
    this.uploaderValue = uploadCallFrom(sink);
  }

  /** Alias for setAttachments. */
  setUploader(sink: AttachmentSink | null): void {
    this.setAttachments(sink);
  }

  /** Alias for setAttachments. */
  useAttachments(sink: AttachmentSink | null): void {
    this.setAttachments(sink);
  }

  /**
   * Upload one file for `sessionId` and render only the confirmed receipt.
   *
   * The method keeps the composer text untouched on every path. A local
   * non-PNG or oversized file is refused before I/O; the daemon still performs
   * the authoritative W16 validation. A late response or error from an older
   * session generation is discarded without changing the new session.
   */
  async attach(file: File, sessionId: string): Promise<void> {
    if (!isFileLike(file)) {
      throw new TypeError("attach requires a File-like blob");
    }
    assertSessionId(sessionId);
    const token = this.activateForAttach(sessionId);
    const textBefore = this.text;
    try {
      if (!isPngMime(file.type)) {
        throw new ComposerAttachmentError(
          `Attachment ${safeName(file)} is not ${COMPOSER_ATTACHMENT_MIME}`,
          "unsupported-mime",
          { mime: file.type || null },
        );
      }
      if (
        typeof file.size === "number" &&
        Number.isFinite(file.size) &&
        file.size > this.maxBytesValue
      ) {
        throw new ComposerAttachmentError(
          `Attachment ${safeName(file)} is ${file.size} bytes; the limit is ${this.maxBytesValue}`,
          "too-large",
          { size_bytes: file.size, max_bytes: this.maxBytesValue },
        );
      }
      const uploader = this.uploaderValue;
      if (uploader === null) {
        throw new ComposerAttachmentError(
          "No attachment uploader is configured",
          "no-uploader",
        );
      }

      const raw = await uploader(file, token.sessionId);
      if (!this.isCurrent(token)) {
        return;
      }
      const attachment = normalizeAttachmentReceipt(raw, {
        maxBytes: this.maxBytesValue,
        maxPixels: this.maxPixelsValue,
      });
      if (attachment.generation !== null &&
          attachment.generation !== token.generation) {
        return;
      }
      if (
        attachment.sessionId !== null &&
        attachment.sessionId !== token.sessionId
      ) {
        throw new ComposerAttachmentError(
          `Attachment receipt belongs to session ${attachment.sessionId}, not ${token.sessionId}`,
          "session-mismatch",
          {
            expected_session_id: token.sessionId,
            received_session_id: attachment.sessionId,
          },
        );
      }
      this.renderAttachment(attachment, token.sessionId);
      this.lastErrorValue = null;
    } catch (error) {
      if (!this.isCurrent(token)) {
        return;
      }
      const refusal = asAttachmentError(error);
      this.lastErrorValue = refusal;
      this.onErrorValue?.(refusal);
    } finally {
      if (this.text !== textBefore) {
        this.text = textBefore;
      }
    }
  }

  /**
   * Render one already-confirmed receipt for the current (or given) session.
   *
   * Callers that own the awaited HTTP response use this method; `attach` uses
   * it after checking the captured session generation.
   */
  renderAttachment(
    receipt: unknown,
    sessionId: string | null = this.activeSessionIdValue,
  ): HTMLElement | null {
    const attachment = isNormalizedAttachment(receipt)
      ? receipt
      : normalizeAttachmentReceipt(receipt, {
          maxBytes: this.maxBytesValue,
          maxPixels: this.maxPixelsValue,
        });
    if (
      sessionId !== null &&
      attachment.sessionId !== null &&
      attachment.sessionId !== sessionId
    ) {
      const refusal = new ComposerAttachmentError(
        `Attachment receipt belongs to session ${attachment.sessionId}, not ${sessionId}`,
        "session-mismatch",
        {
          expected_session_id: sessionId,
          received_session_id: attachment.sessionId,
        },
      );
      this.lastErrorValue = refusal;
      this.onErrorValue?.(refusal);
      return null;
    }
    this.ensureAttachmentsRoot();
    const previous = this.chipsById.get(attachment.attachmentId);
    const chip = previous ??
      createAttachmentChip(
        this.documentValue,
        attachment,
        sessionId ?? attachment.sessionId,
      );
    applyAttachmentChip(
      chip,
      attachment,
      sessionId ?? attachment.sessionId,
    );
    this.attachmentsById.set(attachment.attachmentId, attachment);
    this.chipsById.set(attachment.attachmentId, chip);
    if (previous === undefined) {
      this.attachmentsRootValue.append(chip);
    }
    markComposerCount(this.attachmentsRootValue);
    this.rootValue.dataset.attachments = String(this.chipsById.size);
    this.rootValue.dataset.sessionId =
      this.activeSessionIdValue ?? "";
    this.onAttachmentValue?.(attachment);
    return chip;
  }

  /** Remove one confirmed chip and forget its receipt. */
  removeAttachment(attachmentId: string): boolean {
    if (!this.attachmentsById.delete(attachmentId)) {
      return false;
    }
    const chip = this.chipsById.get(attachmentId);
    if (chip !== undefined) {
      chip.remove?.();
      this.chipsById.delete(attachmentId);
    }
    markComposerCount(this.attachmentsRootValue);
    this.rootValue.dataset.attachments = String(this.chipsById.size);
    return true;
  }

  /** Forget every chip and receipt of the current session. */
  clearAttachments(): void {
    this.attachmentsById.clear();
    this.chipsById.clear();
    clearChildren(this.attachmentsRootValue);
    markComposerCount(this.attachmentsRootValue);
    this.rootValue.dataset.attachments = "0";
  }

  private ensureAttachmentsRoot(): void {
    const host = this.attachmentsRootValue;
    if (host === this.rootValue || isDescendant(this.rootValue, host)) {
      return;
    }
    const existing = findAttachmentHost(this.rootValue);
    this.attachmentsRootValue =
      existing ?? createAttachmentHost(this.documentValue, this.rootValue);
  }

  private activateForAttach(sessionId: string): ComposerSessionToken {
    if (
      this.activeSessionIdValue === sessionId &&
      this.sessionGenerationValue > 0
    ) {
      return {
        sessionId,
        generation: this.sessionGenerationValue,
      };
    }
    return this.beginSession(sessionId);
  }

  private isCurrent(token: ComposerSessionToken): boolean {
    return (
      this.activeSessionIdValue === token.sessionId &&
      this.sessionGenerationValue === token.generation
    );
  }
}

/** Convenience entry point for a caller that only has a sink and a root. */
export async function attachPng(
  file: File,
  sessionId: string,
  rootOrOptions: HTMLElement | ComposerViewOptions,
  sink?: AttachmentSink | null,
): Promise<void> {
  const view = isElement(rootOrOptions)
    ? new ComposerView(rootOrOptions as HTMLElement, sink ?? null)
    : new ComposerView(rootOrOptions as ComposerViewOptions);
  await view.attach(file, sessionId);
}

function normalizeComposerInput(
  first: ComposerViewOptions | HTMLElement,
  second: ComposerViewOptions | AttachmentSink | null | undefined,
): NormalizedOptions & {
  readonly uploader: AttachmentSink | null;
} {
  let root: HTMLElement | null = null;
  let options: ComposerViewOptions = {};
  if (isElement(first)) {
    root = first as HTMLElement;
    if (isSink(second)) {
      options = { attachments: second };
    } else if (second !== null && second !== undefined) {
      options = second;
    }
  } else {
    options = first as ComposerViewOptions;
    root = options.root ?? null;
  }
  if (root === null) {
    throw new TypeError("ComposerView requires a root element");
  }
  const owner = options.document ?? root.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("ComposerView root must belong to a document");
  }
  const uploader =
    options.uploader ??
    options.upload ??
    options.attachmentSink ??
    options.attachments ??
    options.transport ??
    null;
  return {
    ...options,
    root,
    document: owner,
    uploader,
  };
}

function uploadCallFrom(sink: AttachmentSink | null | undefined): UploadCall | null {
  if (sink === null || sink === undefined) {
    return null;
  }
  if (typeof sink === "function") {
    return async (blob, sessionId) => sink(blob, sessionId);
  }
  if (typeof sink.upload === "function") {
    return async (blob, sessionId) =>
      sink.upload(blob, sessionId);
  }
  return null;
}

function isSink(value: unknown): value is AttachmentSink {
  return (
    typeof value === "function" ||
    (recordOf(value) !== null &&
      typeof (value as { upload?: unknown }).upload === "function")
  );
}

function isFileLike(value: unknown): value is File {
  if (recordOf(value) === null && typeof value !== "function") {
    return false;
  }
  const candidate = value as {
    readonly type?: unknown;
    readonly size?: unknown;
    readonly arrayBuffer?: unknown;
  };
  return (
    typeof candidate.type === "string" ||
    typeof candidate.arrayBuffer === "function" ||
    typeof candidate.size === "number"
  );
}

function isPngMime(value: unknown): boolean {
  if (value === undefined || value === null) {
    // A synthetic Blob may omit the type; the daemon still checks the bytes.
    return true;
  }
  if (typeof value !== "string") {
    return false;
  }
  if (value.length === 0) {
    return true;
  }
  return value.split(";", 1)[0]!.trim().toLowerCase() ===
    COMPOSER_ATTACHMENT_MIME;
}

function assertSessionId(sessionId: string): void {
  if (typeof sessionId !== "string" || sessionId.trim().length === 0) {
    throw new TypeError("sessionId must be a non-empty string");
  }
}

function receiptError(
  message: string,
  reason: ComposerAttachmentRefusalReason = "invalid-receipt",
  details: Readonly<Record<string, unknown>> = {},
): ComposerAttachmentError {
  return new ComposerAttachmentError(message, reason, details);
}

function asAttachmentError(error: unknown): ComposerAttachmentError {
  if (error instanceof ComposerAttachmentError) {
    return error;
  }
  if (error instanceof Error) {
    return new ComposerAttachmentError(
      error.message.length > 0 ? error.message : "Attachment upload failed",
      "upload-failed",
    );
  }
  if (recordOf(error) !== null) {
    const record = error as Record<string, unknown>;
    const details = recordOf(record["details"]);
    const reason = textOf(record["reason"]) ?? textOf(details?.["reason"]);
    return new ComposerAttachmentError(
      errorText(record["message"] ?? record["error"]) ??
        "Attachment upload failed",
      attachmentReason(reason) ?? "upload-failed",
      details ?? {},
    );
  }
  return new ComposerAttachmentError(
    errorText(error) ?? "Attachment upload failed",
    "upload-failed",
  );
}

function attachmentReason(
  value: string | null,
): ComposerAttachmentRefusalReason | null {
  switch (value) {
    case "invalid-file":
    case "invalid-session":
    case "unsupported-mime":
    case "too-large":
    case "invalid-receipt":
    case "session-mismatch":
    case "stale-session":
    case "upload-failed":
    case "no-uploader":
      return value;
    default:
      return null;
  }
}

function receiptId(raw: Record<string, unknown> | null): string | null {
  if (raw === null) {
    return null;
  }
  return textOf(
    firstValue(raw, [
      "attachment_id",
      "attachmentId",
      "attachmentID",
      "id",
      "verified_path",
      "verifiedPath",
      "stored_path",
      "storedPath",
      "path",
      "url",
      "href",
    ]),
  );
}

function createAttachmentChip(
  owner: Document,
  attachment: NormalizedAttachment,
  sessionId: string | null,
): HTMLElement {
  const chip = owner.createElement("span");
  chip.className = "attachment-chip composer-attachment";
  applyAttachmentChip(chip, attachment, sessionId);
  return chip;
}

function applyAttachmentChip(
  chip: HTMLElement,
  attachment: NormalizedAttachment,
  sessionId: string | null,
): void {
  chip.dataset.kind = "attachment";
  chip.dataset.attachmentId = attachment.attachmentId;
  chip.dataset.contentType = attachment.contentType;
  if (sessionId !== null) {
    chip.dataset.sessionId = sessionId;
  } else {
    delete chip.dataset.sessionId;
  }
  if (attachment.width !== null) {
    chip.dataset.width = String(attachment.width);
  } else {
    delete chip.dataset.width;
  }
  if (attachment.height !== null) {
    chip.dataset.height = String(attachment.height);
  } else {
    delete chip.dataset.height;
  }
  if (attachment.sizeBytes !== null) {
    chip.dataset.sizeBytes = String(attachment.sizeBytes);
  } else {
    delete chip.dataset.sizeBytes;
  }
  if (attachment.path !== null) {
    chip.dataset.path = attachment.path;
  } else {
    delete chip.dataset.path;
  }
  chip.title = attachmentLabel(attachment);
  chip.textContent = attachmentLabel(attachment);
}

function attachmentLabel(attachment: NormalizedAttachment): string {
  const parts: string[] = [attachment.attachmentId];
  if (
    attachment.path !== null &&
    attachment.path !== attachment.attachmentId
  ) {
    parts.push(attachment.path);
  }
  if (attachment.width !== null && attachment.height !== null) {
    parts.push(`${attachment.width}\u00d7${attachment.height}`);
  }
  if (attachment.sizeBytes !== null) {
    parts.push(`${attachment.sizeBytes} B`);
  }
  return parts.join(" \u00b7 ");
}

function findChip(host: HTMLElement, attachmentId: string | undefined): HTMLElement | null {
  if (attachmentId === undefined) {
    return null;
  }
  for (const child of childElements(host)) {
    if (
      child.dataset.attachmentId === attachmentId &&
      classNames(child).includes("attachment-chip")
    ) {
      return child;
    }
  }
  return null;
}

function attachmentHostFor(root: HTMLElement): HTMLElement {
  return findAttachmentHost(root) ?? root;
}

function findAttachmentHost(root: HTMLElement): HTMLElement | null {
  if (isAttachmentHost(root)) {
    return root;
  }
  for (const node of descendants(root)) {
    if (isAttachmentHost(node)) {
      return node;
    }
  }
  return null;
}

function isAttachmentHost(node: HTMLElement): boolean {
  return (
    classNames(node).includes("composer-attachments") ||
    classNames(node).includes("attachment-host") ||
    node.dataset.role === "attachments"
  );
}

function findTextControl(root: HTMLElement): TextControl | null {
  if (isTextControl(root)) {
    return root as TextControl;
  }
  for (const node of descendants(root)) {
    if (isTextControl(node)) {
      return node as TextControl;
    }
  }
  return null;
}

function isTextControl(node: HTMLElement): boolean {
  const tag = node.tagName.toLowerCase();
  if (tag === "textarea" || tag === "input") {
    return true;
  }
  if (node.dataset.role === "composer-text") {
    return true;
  }
  return node.getAttribute?.("contenteditable") === "true";
}

function createTextControl(owner: Document): TextControl {
  const input = owner.createElement("textarea") as TextControl;
  input.className = "composer-input";
  input.dataset.role = "composer-text";
  (input as { placeholder?: string }).placeholder = "Message";
  return input;
}

function createAttachmentHost(owner: Document, root: HTMLElement): HTMLElement {
  const host = owner.createElement("div");
  host.className = "composer-attachments";
  host.dataset.role = "attachments";
  const parent =
    isTextControl(root) && root.parentElement !== null
      ? root.parentElement
      : root;
  parent.append(host);
  return host;
}

function markComposerCount(host: HTMLElement): void {
  host.dataset.count = String(countChips(host));
}

function countChips(host: HTMLElement): number {
  return childElements(host).filter((node) =>
    classNames(node).includes("attachment-chip"),
  ).length;
}

function clearChildren(node: HTMLElement): void {
  if (typeof node.replaceChildren === "function") {
    node.replaceChildren();
    return;
  }
  node.textContent = "";
  const children = childElements(node);
  for (const child of children) {
    child.remove?.();
  }
}

function defaultAttachmentRoot(): HTMLElement | null {
  if (typeof document === "undefined") {
    return null;
  }
  const query =
    typeof document.querySelector === "function"
      ? (selector: string): HTMLElement | null =>
          document.querySelector(selector) as HTMLElement | null
      : (): HTMLElement | null => null;
  return (
    query("#composer-attachments") ??
    query("[data-composer-attachments]") ??
    query(".composer-attachments") ??
    document.body ??
    document.documentElement ??
    null
  );
}

function isDescendant(root: HTMLElement, node: HTMLElement): boolean {
  return descendants(root).some((child) => child === node);
}

function descendants(root: HTMLElement): HTMLElement[] {
  const found: HTMLElement[] = [];
  const visit = (node: HTMLElement): void => {
    for (const child of childElements(node)) {
      found.push(child);
      visit(child);
    }
  };
  visit(root);
  return found;
}

function childElements(node: HTMLElement): HTMLElement[] {
  const children = (node as unknown as {
    readonly children?: ArrayLike<unknown>;
  }).children;
  if (children === undefined || children === null) {
    return [];
  }
  const result: HTMLElement[] = [];
  for (let index = 0; index < children.length; index += 1) {
    const child = children[index];
    if (isElement(child)) {
      result.push(child as HTMLElement);
    }
  }
  return result;
}

function classNames(node: HTMLElement): string[] {
  return typeof node.className === "string"
    ? node.className.split(/\s+/).filter((name) => name.length > 0)
    : [];
}

function isElement(value: unknown): boolean {
  return (
    recordOf(value) !== null &&
    typeof (value as { tagName?: unknown }).tagName === "string"
  );
}

function isNormalizedAttachment(value: unknown): value is NormalizedAttachment {
  const record = recordOf(value);
  return (
    record !== null &&
    typeof record["attachmentId"] === "string" &&
    record["attachmentId"].length > 0 &&
    record["contentType"] === COMPOSER_ATTACHMENT_MIME
  );
}

function recordOf(value: unknown): Record<string, unknown> | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return null;
  }
  return value as Record<string, unknown>;
}

function firstValue(
  record: Record<string, unknown>,
  names: readonly string[],
): unknown {
  for (const name of names) {
    if (record[name] !== undefined && record[name] !== null) {
      return record[name];
    }
  }
  return undefined;
}

function textOf(value: unknown): string | null {
  if (typeof value === "string") {
    return nonEmptyText(value);
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  return null;
}

function nonEmptyText(value: string): string | null {
  return value.trim().length === 0 ? null : value;
}

function errorText(value: unknown): string | null {
  if (typeof value === "string" && value.trim().length > 0) {
    return value;
  }
  const record = recordOf(value);
  if (record !== null) {
    return textOf(record["message"]) ?? textOf(record["detail"]);
  }
  return null;
}

function positiveInteger(value: unknown): number | null {
  const number =
    typeof value === "number"
      ? value
      : typeof value === "string" && /^\d+$/.test(value.trim())
        ? Number(value)
        : Number.NaN;
  return Number.isSafeInteger(number) && number > 0 ? number : null;
}

function nonNegativeInteger(value: unknown): number | null {
  const number =
    typeof value === "number"
      ? value
      : typeof value === "string" && /^\d+$/.test(value.trim())
        ? Number(value)
        : Number.NaN;
  return Number.isSafeInteger(number) && number >= 0 ? number : null;
}

function positiveLimit(value: number | undefined, fallback: number): number {
  return typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value > 0
    ? value
    : fallback;
}

function safeName(file: File): string {
  const name = (file as { readonly name?: unknown }).name;
  return typeof name === "string" && name.length > 0 ? name : "file";
}
