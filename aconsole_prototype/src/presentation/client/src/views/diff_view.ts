/**
 * Diff view: show exactly one selected checkpoint.
 *
 * The panel keeps the selection generation next to the selected checkpoint
 * id. A response is rendered only when it belongs to the current selection:
 * an older generation, another checkpoint id, or another ref is refused and
 * the previous image stays on screen. This is what makes two outstanding
 * requests safe when the older answer arrives last.
 *
 * Diff text is written with `textContent`, so a patch that contains HTML is
 * still shown as patch text. Paths are taken from the response when present
 * and otherwise derived from the unified diff headers. Rendering is O(B) in
 * the diff bytes; the retained state is the current selection and its image.
 */

export interface DiffSelection {
  readonly checkpointId?: string;
  readonly checkpoint_id?: string;
  readonly id?: string;
  readonly generation?: number;
  readonly selectionGeneration?: number;
  readonly selection_generation?: number;
  readonly ref?: string;
  readonly checkpointRef?: string;
  readonly checkpoint_ref?: string;
}

export interface CheckpointDiff {
  readonly checkpoint_id?: string;
  readonly checkpointId?: string;
  readonly id?: string;
  readonly ref?: string;
  readonly checkpoint_ref?: string;
  readonly checkpointRef?: string;
  readonly diff?: string;
  readonly patch?: string;
  readonly unified_diff?: string;
  readonly unifiedDiff?: string;
  readonly paths?: readonly string[];
  readonly files?: readonly string[];
  readonly changed_paths?: readonly string[];
  readonly title?: string;
  readonly truncated?: boolean;
  readonly checkpoint?: unknown;
}

export type DiffRefusal =
  | "invalid-selection"
  | "invalid-response"
  | "checkpoint-mismatch"
  | "not-selected"
  | "stale-selection"
  | "ref-mismatch";

interface NormalizedSelection {
  readonly checkpointId: string;
  readonly generation: number | null;
  readonly ref: string | null;
}

interface NormalizedResponse {
  readonly checkpointId: string;
  readonly ref: string;
  readonly diff: string;
  readonly paths: readonly string[];
  readonly title: string | null;
  readonly truncated: boolean;
}

interface SelectedCheckpoint {
  readonly checkpointId: string;
  readonly ref: string | null;
  readonly generation: number;
}

interface AppliedCheckpoint extends NormalizedResponse {
  readonly generation: number;
}

type RawRecord = Readonly<Record<string, unknown>>;

const ID_FIELDS = ["checkpointId", "checkpoint_id", "id"] as const;
const REF_FIELDS = ["checkpointRef", "checkpoint_ref", "ref"] as const;
const DIFF_FIELDS = [
  "diff",
  "patch",
  "unified_diff",
  "unifiedDiff",
  "text",
] as const;
const PATH_FIELDS = ["paths", "files", "changed_paths", "changedPaths"] as const;
const GENERATION_FIELDS = [
  "generation",
  "selectionGeneration",
  "selection_generation",
] as const;

/**
 * Render the diff of one checkpoint into an explicit root, or into
 * `#diff`/`[data-diff]`.
 *
 * The contract entry point for the shell is `DiffView.showDiff`; this
 * function is the same operation on a shared view bound to `root`.
 */
export function showDiff(
  selection: DiffSelection,
  response: CheckpointDiff,
  root?: HTMLElement | null,
): boolean {
  return sharedView(root).showDiff(selection, response);
}

/** Start a new request for `checkpointId` on a shared panel. */
export function selectDiff(
  checkpointId: string,
  ref?: string | null,
  root?: HTMLElement | null,
): DiffSelection {
  return sharedView(root).select(checkpointId, ref);
}

/**
 * Pure renderer for a response that is already known to be current.
 *
 * Accepts either the whole `CheckpointDiff` or raw diff text together with
 * its selection. It deliberately bypasses the stale-response gate; callers
 * that own an async request should use `showDiff`.
 */
export function renderDiff(
  diff: string | CheckpointDiff,
  selection?: DiffSelection | null,
  root?: HTMLElement | null,
): void {
  const target = requireRoot(root ?? defaultDiffRoot());
  const selected = selection === undefined || selection === null
    ? null
    : normalizeSelection(selection);
  const raw: RawRecord = typeof diff === "string"
    ? { ...(selected ?? {}), diff }
    : (diff as RawRecord);
  const checkpointId =
    selected?.checkpointId ?? firstText(raw, ID_FIELDS) ?? idFromRef(
      firstText(raw, REF_FIELDS),
    );
  const ref = selected?.ref ?? firstText(raw, REF_FIELDS) ?? null;
  if (checkpointId === null || ref === null) {
    throw new TypeError("renderDiff requires a checkpoint id and an exact ref");
  }
  const normalized = normalizeResponse(raw, checkpointId, ref);
  if (normalized === null) {
    throw new TypeError("renderDiff requires a string diff and an exact ref");
  }
  renderApplied(target, {
    ...normalized,
    generation: selected?.generation ?? 0,
  });
}

/**
 * Interactive Diff panel bound to its root element.
 *
 * `select` starts a request and returns the selection token that must be
 * passed back with the response. `showDiff` accepts the token only while it
 * still names the latest generation and checkpoint; every refusal leaves the
 * last rendered checkpoint untouched.
 */
export class DiffView {
  private readonly root: HTMLElement;

  private selectedValue: SelectedCheckpoint | null = null;

  private appliedValue: AppliedCheckpoint | null = null;

  private generationValue = 0;

  private refusalValue: DiffRefusal | null = null;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
  }

  /** Stable id of the latest requested checkpoint, or null. */
  get selectedCheckpointId(): string | null {
    return this.selectedValue?.checkpointId ?? null;
  }

  /** Alias used by presenters that call the selection simply `selectedId`. */
  get selectedId(): string | null {
    return this.selectedCheckpointId;
  }

  /** Exact ref bound to the latest request, when the caller supplied one. */
  get selectedRef(): string | null {
    return this.selectedValue?.ref ?? null;
  }

  /** Monotonic generation of the latest request. */
  get selectionGeneration(): number {
    return this.selectedValue?.generation ?? this.generationValue;
  }

  /** Stable id of the checkpoint currently on screen, or null. */
  get displayedCheckpointId(): string | null {
    return this.appliedValue?.checkpointId ?? null;
  }

  get displayedRef(): string | null {
    return this.appliedValue?.ref ?? null;
  }

  /** The rendered diff text, or null before the first accepted response. */
  get diff(): string | null {
    return this.appliedValue?.diff ?? null;
  }

  get currentDiff(): string | null {
    return this.diff;
  }

  /** Exact ref of the rendered checkpoint, or null. */
  get ref(): string | null {
    return this.displayedRef ?? this.selectedRef;
  }

  /** The complete accepted image for consumers such as W20. */
  get snapshot(): AppliedCheckpoint | null {
    return this.appliedValue;
  }

  /** Last refusal reason, cleared by the next `select` or accepted answer. */
  get lastRefusal(): DiffRefusal | null {
    return this.refusalValue;
  }

  get refusal(): DiffRefusal | null {
    return this.refusalValue;
  }

  /**
   * Start one request for `checkpointId`.
   *
   * The returned token carries the new generation. The current image is not
   * cleared: it remains visible until a response for this or a newer
   * selection is accepted.
   */
  select(checkpointId: string, ref?: string | null): DiffSelection {
    const safeId = requiredText(checkpointId, "checkpointId");
    const safeRef = ref === undefined || ref === null
      ? null
      : requiredText(ref, "ref");
    this.generationValue += 1;
    this.selectedValue = {
      checkpointId: safeId,
      ref: safeRef,
      generation: this.generationValue,
    };
    this.refusalValue = null;
    return {
      checkpointId: safeId,
      generation: this.generationValue,
      ...(safeRef === null ? {} : { ref: safeRef }),
    };
  }

  /** Alias for callers that name the start of a request `beginSelection`. */
  beginSelection(checkpointId: string, ref?: string | null): DiffSelection {
    return this.select(checkpointId, ref);
  }

  /** Alias for callers that keep one token per RPC request. */
  requestSelection(checkpointId: string, ref?: string | null): DiffSelection {
    return this.select(checkpointId, ref);
  }

  /**
   * Apply one response if `selection` still owns the panel.
   *
   * The response must name the same checkpoint and the exact same ref. A
   * generation below the current one, or the same generation for another
   * checkpoint, is refused before any DOM work.
   */
  showDiff(selection: DiffSelection, response: CheckpointDiff): boolean {
    const requested = normalizeSelection(selection);
    if (requested === null) {
      this.refusalValue = "invalid-selection";
      return false;
    }

    const current = this.selectedValue;
    const generation = requested.generation ?? current?.generation ?? 0;
    if (!safeGeneration(generation)) {
      this.refusalValue = "invalid-selection";
      return false;
    }
    if (current !== null) {
      if (generation < current.generation) {
        this.refusalValue = "stale-selection";
        return false;
      }
      if (
        generation === current.generation &&
        requested.checkpointId !== current.checkpointId
      ) {
        this.refusalValue = "not-selected";
        return false;
      }
    }

    const expectedRef =
      requested.ref ??
      (current?.checkpointId === requested.checkpointId
        ? current.ref
        : null);
    const normalized = normalizeResponse(
      response,
      requested.checkpointId,
      expectedRef,
    );
    if (normalized === null) {
      this.refusalValue = "invalid-response";
      return false;
    }
    if (normalized.checkpointId !== requested.checkpointId) {
      this.refusalValue = "checkpoint-mismatch";
      return false;
    }
    if (expectedRef !== null && normalized.ref !== expectedRef) {
      this.refusalValue = "ref-mismatch";
      return false;
    }
    if (requested.ref !== null && normalized.ref !== requested.ref) {
      this.refusalValue = "ref-mismatch";
      return false;
    }

    const applied: AppliedCheckpoint = {
      ...normalized,
      generation,
    };
    this.appliedValue = applied;
    this.selectedValue = {
      checkpointId: requested.checkpointId,
      ref: expectedRef ?? normalized.ref,
      generation,
    };
    this.generationValue = Math.max(this.generationValue, generation);
    this.refusalValue = null;
    renderApplied(this.root, applied);
    return true;
  }

  /** Short alias used by presenters that treat every panel as a renderer. */
  apply(selection: DiffSelection, response: CheckpointDiff): boolean {
    return this.showDiff(selection, response);
  }

  /** Remove the rendered image and forget the current selection. */
  clear(): void {
    this.generationValue += 1;
    this.selectedValue = null;
    this.appliedValue = null;
    this.refusalValue = null;
    this.root.replaceChildren();
  }
}

const sharedViews = new WeakMap<HTMLElement, DiffView>();

function sharedView(root?: HTMLElement | null): DiffView {
  const target = requireRoot(root ?? defaultDiffRoot());
  let view = sharedViews.get(target);
  if (view === undefined) {
    view = new DiffView(target);
    sharedViews.set(target, view);
  }
  return view;
}

function renderApplied(root: HTMLElement, applied: AppliedCheckpoint): void {
  const owner = root.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Diff root must belong to a document");
  }

  const section = owner.createElement("section");
  section.className = "diff-view";
  section.dataset.checkpointId = applied.checkpointId;
  section.dataset.checkpointRef = applied.ref;
  section.dataset.generation = String(applied.generation);
  section.tabIndex = 0;

  const header = owner.createElement("header");
  header.className = "diff-header";
  header.dataset.checkpointId = applied.checkpointId;

  const title = owner.createElement("h2");
  title.className = "diff-title";
  title.textContent =
    applied.title === null
      ? `Checkpoint ${applied.checkpointId}`
      : `${applied.title} · ${applied.checkpointId}`;

  const id = owner.createElement("code");
  id.className = "diff-checkpoint-id";
  id.dataset.checkpointId = applied.checkpointId;
  id.textContent = applied.checkpointId;

  const ref = owner.createElement("code");
  ref.className = "diff-ref";
  ref.dataset.checkpointId = applied.checkpointId;
  ref.textContent = applied.ref;

  header.append(title, id, ref);

  const nodes: HTMLElement[] = [header];
  if (applied.paths.length > 0) {
    const paths = owner.createElement("ul");
    paths.className = "diff-paths";
    paths.dataset.checkpointId = applied.checkpointId;
    for (const path of applied.paths) {
      const item = owner.createElement("li");
      item.className = "diff-path";
      item.dataset.path = path;
      item.dataset.checkpointId = applied.checkpointId;
      item.textContent = path;
      paths.append(item);
    }
    nodes.push(paths);
  }

  const pre = owner.createElement("pre");
  pre.className = "diff-text";
  pre.dataset.checkpointId = applied.checkpointId;
  pre.dataset.checkpointRef = applied.ref;
  pre.textContent = applied.diff;
  nodes.push(pre);

  if (applied.diff.length === 0) {
    const empty = owner.createElement("p");
    empty.className = "diff-empty";
    empty.textContent = "No changes in this checkpoint";
    nodes.push(empty);
  }
  if (applied.truncated) {
    const note = owner.createElement("p");
    note.className = "diff-truncated";
    note.textContent = "Diff is truncated";
    nodes.push(note);
  }

  section.append(...nodes);
  root.replaceChildren(section);
}

function normalizeSelection(
  value: DiffSelection | null | undefined,
): NormalizedSelection | null {
  if (!isRecord(value)) {
    return null;
  }
  const checkpointId = firstText(value, ID_FIELDS);
  if (checkpointId === null) {
    return null;
  }
  const generation = integerField(value, GENERATION_FIELDS);
  if (generation !== undefined && !safeGeneration(generation)) {
    return null;
  }
  return {
    checkpointId,
    generation: generation ?? null,
    ref: firstText(value, REF_FIELDS),
  };
}

function normalizeResponse(
  value: CheckpointDiff,
  fallbackId: string,
  fallbackRef: string | null,
): NormalizedResponse | null {
  if (!isRecord(value)) {
    return null;
  }
  const nested = isRecord(value.checkpoint) ? value.checkpoint : null;
  const record: RawRecord = nested === null ? value : { ...nested, ...value };
  const ref = firstText(record, REF_FIELDS) ?? fallbackRef;
  const checkpointId =
    firstText(record, ID_FIELDS) ?? idFromRef(ref) ?? fallbackId;
  const diff = stringField(record, DIFF_FIELDS);
  if (ref === null || checkpointId === null || diff === null) {
    return null;
  }
  const declaredPaths = stringArrayField(record, PATH_FIELDS);
  return {
    checkpointId,
    ref,
    diff,
    paths: declaredPaths ?? pathsFromDiff(diff),
    title: firstText(record, ["title", "label", "summary"]),
    truncated: record["truncated"] === true,
  };
}

function pathsFromDiff(diff: string): readonly string[] {
  const found = new Set<string>();
  for (const line of diff.split(/\r?\n/)) {
    if (line.startsWith("diff --git ")) {
      const tokens = tokenizeGitPathLine(line.slice("diff --git ".length));
      if (tokens.length >= 2) {
        addPath(found, tokens[0]!);
        addPath(found, tokens[1]!);
      }
      continue;
    }
    if (line.startsWith("--- ") || line.startsWith("+++ ")) {
      addPath(found, line.slice(4).trim());
      continue;
    }
    if (
      line.startsWith("rename from ") ||
      line.startsWith("rename to ") ||
      line.startsWith("copy from ") ||
      line.startsWith("copy to ")
    ) {
      addPath(found, line.slice(line.indexOf(" ") + 1).trim());
    }
  }
  return [...found];
}

function addPath(paths: Set<string>, raw: string): void {
  const path = normalizeDiffPath(raw);
  if (path !== null) {
    paths.add(path);
  }
}

function normalizeDiffPath(raw: string): string | null {
  let path = raw;
  if (path.startsWith('"') && path.endsWith('"') && path.length >= 2) {
    const tokens = tokenizeGitPathLine(path);
    path = tokens[0] ?? path.slice(1, -1);
  }
  const tab = path.indexOf("\t");
  if (tab >= 0) {
    path = path.slice(0, tab);
  }
  if (path === "/dev/null") {
    return null;
  }
  if (path.startsWith("a/") || path.startsWith("b/")) {
    path = path.slice(2);
  }
  return path.length === 0 ? null : path;
}

function tokenizeGitPathLine(value: string): string[] {
  const tokens: string[] = [];
  let current = "";
  let quoted = false;
  let escaped = false;
  for (const char of value) {
    if (escaped) {
      current += char;
      escaped = false;
      continue;
    }
    if (quoted && char === "\\") {
      escaped = true;
      continue;
    }
    if (char === '"') {
      quoted = !quoted;
      continue;
    }
    if (char === " " && !quoted) {
      if (current.length > 0) {
        tokens.push(current);
        current = "";
      }
      continue;
    }
    current += char;
  }
  if (current.length > 0) {
    tokens.push(current);
  }
  return tokens;
}

function idFromRef(ref: string | null): string | null {
  if (ref === null) {
    return null;
  }
  const marker = "refs/aconsole/checkpoints/";
  if (ref.startsWith(marker)) {
    const body = ref.slice(marker.length);
    return body.length === 0 ? null : body;
  }
  const parts = ref.split("/").filter((part) => part.length > 0);
  return parts.length === 0 ? null : parts[parts.length - 1]!;
}

function firstText(
  value: RawRecord | null,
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

function stringField(
  value: RawRecord,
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

function integerField(
  value: RawRecord,
  names: readonly string[],
): number | undefined {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "number") {
      return field;
    }
  }
  return undefined;
}

function stringArrayField(
  value: RawRecord,
  names: readonly string[],
): readonly string[] | null {
  for (const name of names) {
    const field = value[name];
    if (Array.isArray(field)) {
      const paths: string[] = [];
      for (const entry of field) {
        if (typeof entry === "string" && entry.length > 0) {
          paths.push(entry);
        }
      }
      return paths;
    }
  }
  return null;
}

function safeGeneration(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 0;
}

function requiredText(value: string, name: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new TypeError(`${name} must be a non-empty string`);
  }
  return value;
}

function requireRoot(root: HTMLElement): HTMLElement {
  if (root === null || root === undefined) {
    throw new TypeError("Diff root is required");
  }
  return root;
}

function defaultDiffRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new TypeError("Diff root is required outside a document");
  }
  const found = document.querySelector<HTMLElement>("#diff, [data-diff]");
  return found ?? document.body;
}

function isRecord(value: unknown): value is RawRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
