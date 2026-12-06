import type { StreamItem } from "../contracts/stream";

/** One key/value row shown in the expandable part of a Stream entry. */
export interface StreamMetadataEntry {
  readonly name: string;
  readonly value: string;
}

/** A raw StreamItem with the fields the Stream view needs to display it. */
export interface NormalizedStreamItem {
  readonly item: StreamItem;
  readonly sessionId: string;
  readonly type: string;
  readonly summary: string;
  readonly metadata: readonly StreamMetadataEntry[];
  readonly isRead: boolean;
  readonly isError: boolean;
}

/**
 * A run of stream entries that can share one row.
 *
 * A read group holds only adjacent reads of the same tab, session, and type.
 * Every other entry is a single group, so rendering a group never changes the
 * original event order.
 */
export interface StreamGroup {
  readonly tabId: string;
  readonly sessionId: string;
  readonly type: string;
  readonly summary: string;
  readonly items: readonly NormalizedStreamItem[];
  readonly isReadGroup: boolean;
  readonly isError: boolean;
}

const READ_KINDS = new Set([
  "read",
  "file_read",
  "read_file",
  "read_file_result",
  "read_result",
]);

const READ_TOOLS = new Set([
  "read",
  "read_file",
  "file_read",
  "readfile",
  "readfilestool",
]);

const ERROR_KINDS = new Set([
  "error",
  "failure",
  "failed",
  "tool_failure",
  "tool_error",
  "tool_result_error",
  "exception",
]);

const ERROR_STATES = new Set(["error", "failed", "failure", "fatal"]);

/**
 * Show the normalized Stream in `root`.
 *
 * The function accepts an explicit root. Without one it uses a stream host in
 * the current document (`#stream` or `[data-stream]`) and finally its body.
 */
export function renderStream(
  items: readonly StreamItem[],
  root?: HTMLElement | null,
): void {
  renderInto(root ?? defaultStreamRoot(), items);
}

/** The Stream panel, bound to the element that owns the event rows. */
export class StreamView {
  private readonly root: HTMLElement;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
  }

  /** Replace the panel contents with `items` in their original order. */
  renderStream(items: readonly StreamItem[]): void {
    renderInto(this.root, items);
  }

  /** Short alias for callers that treat every panel as a renderer. */
  render(items: readonly StreamItem[]): void {
    this.renderStream(items);
  }
}

/** Parse and summarize one raw item without touching the DOM. */
export function normalizeStreamItem(item: StreamItem): NormalizedStreamItem {
  const payload = payloadObject(item);
  const sessionId =
    firstText(payload, [
      "session_id",
      "sessionId",
      "sessionID",
      "session",
    ]) ?? item.tab_id;
  const type =
    firstText(payload, ["type", "event", "kind"]) ?? item.kind;
  const isError = errorItem(item, payload);
  const isRead = !isError && readItem(item, payload);
  const metadata = metadataFor(item, payload, sessionId, type);
  return {
    item,
    sessionId,
    type,
    summary: summarize(item, payload, isRead, isError),
    metadata,
    isRead,
    isError,
  };
}

/** Group adjacent compatible reads while leaving every other item separate. */
export function groupStreamItems(
  items: readonly StreamItem[],
): readonly StreamGroup[] {
  const normalized = items.map((item) => normalizeStreamItem(item));
  const groups: MutableStreamGroup[] = [];
  let index = 0;
  while (index < normalized.length) {
    const item = normalized[index]!;
    if (!groupableRead(item)) {
      groups.push(singleGroup(item));
      index += 1;
      continue;
    }

    let end = index + 1;
    while (
      end < normalized.length &&
      compatibleRead(item, normalized[end]!)
    ) {
      end += 1;
    }
    const run = normalized.slice(index, end);
    if (run.length === 1) {
      groups.push(singleGroup(item));
    } else {
      groups.push(readGroup(run));
    }
    index = end;
  }
  return groups;
}

interface MutableStreamGroup extends Omit<StreamGroup, "items"> {
  items: NormalizedStreamItem[];
}

function renderInto(root: HTMLElement, items: readonly StreamItem[]): void {
  const target = requireRoot(root);
  const owner = target.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Stream root must belong to a document");
  }

  const nodes = groupStreamItems(items).map((group) =>
    group.isReadGroup && group.items.length > 1
      ? readGroupNode(owner, group)
      : singleNode(owner, group.items[0]!),
  );
  target.replaceChildren(...nodes);
}

function singleNode(
  owner: Document,
  item: NormalizedStreamItem,
): HTMLElement {
  const entry = owner.createElement("details");
  entry.className = item.isError
    ? "stream-entry stream-error"
    : "stream-entry";
  setData(entry, item);

  const row = owner.createElement("summary");
  row.className = "stream-row";
  row.tabIndex = 0;
  row.textContent = item.summary;

  entry.append(row, metadataNode(owner, item.metadata));
  return entry;
}

function readGroupNode(owner: Document, group: StreamGroup): HTMLElement {
  const entry = owner.createElement("details");
  entry.className = "stream-entry stream-group";
  entry.dataset.kind = group.type;
  entry.dataset.source = group.items[0]!.item.source;
  entry.dataset.sessionId = group.sessionId;
  entry.dataset.type = group.type;
  entry.dataset.grouped = "true";
  entry.dataset.count = String(group.items.length);

  const row = owner.createElement("summary");
  row.className = "stream-row stream-group-row";
  row.tabIndex = 0;
  row.textContent = group.summary;

  const body = owner.createElement("div");
  body.className = "stream-group-items";
  for (const item of group.items) {
    const child = owner.createElement("div");
    child.className = "stream-group-item";
    setData(child, item);

    const childRow = owner.createElement("div");
    childRow.className = "stream-row stream-group-item-row";
    childRow.textContent = item.summary;
    child.append(childRow, metadataNode(owner, item.metadata));
    body.append(child);
  }

  entry.append(row, body);
  return entry;
}

function metadataNode(
  owner: Document,
  entries: readonly StreamMetadataEntry[],
): HTMLElement {
  const list = owner.createElement("dl");
  list.className = "stream-metadata";
  for (const entry of entries) {
    const term = owner.createElement("dt");
    term.textContent = entry.name;
    const value = owner.createElement("dd");
    value.textContent = entry.value;
    list.append(term, value);
  }
  return list;
}

function setData(node: HTMLElement, item: NormalizedStreamItem): void {
  node.dataset.kind = item.item.kind;
  node.dataset.source = item.item.source;
  node.dataset.sessionId = item.sessionId;
  node.dataset.type = item.type;
}

function singleGroup(item: NormalizedStreamItem): MutableStreamGroup {
  return {
    tabId: item.item.tab_id,
    sessionId: item.sessionId,
    type: item.type,
    summary: item.summary,
    items: [item],
    isReadGroup: false,
    isError: item.isError,
  };
}

function readGroup(items: readonly NormalizedStreamItem[]): MutableStreamGroup {
  const first = items[0]!;
  const label = first.type === "read" ? "Read" : capitalize(first.type);
  return {
    tabId: first.item.tab_id,
    sessionId: first.sessionId,
    type: first.type,
    summary: `${label} ${items.length} items: ${first.summary}`,
    items: [...items],
    isReadGroup: true,
    isError: false,
  };
}

function groupableRead(item: NormalizedStreamItem): boolean {
  return item.isRead && !item.isError;
}

function compatibleRead(
  first: NormalizedStreamItem,
  next: NormalizedStreamItem,
): boolean {
  return (
    groupableRead(next) &&
    next.item.tab_id === first.item.tab_id &&
    next.sessionId === first.sessionId &&
    next.type === first.type
  );
}

function summarize(
  item: StreamItem,
  payload: Readonly<Record<string, unknown>> | null,
  isRead: boolean,
  isError: boolean,
): string {
  const direct = firstText(payload, [
    "summary",
    "title",
    "text",
    "line",
    "message",
  ]);
  if (direct !== null) {
    return direct;
  }

  if (isError) {
    const error = textValue(payload?.error);
    if (error !== null && error.length > 0) {
      return error;
    }
    const detail = firstText(payload, ["detail", "reason", "stderr", "output"]);
    if (detail !== null) {
      return detail;
    }
  }

  if (isRead) {
    const path = firstText(payload, [
      "path",
      "file",
      "file_path",
      "filename",
      "target",
      "uri",
    ]);
    if (path !== null) {
      return `Read ${path}${readRange(payload)}`;
    }
    return "Read";
  }

  const tool = firstText(payload, ["tool_name", "name", "tool"]);
  if (tool !== null) {
    return tool;
  }
  const status = firstText(payload, ["status", "state"]);
  if (status !== null) {
    const event = firstText(payload, ["event"]);
    return event === null ? status : `${event}: ${status}`;
  }
  const command = firstText(payload, ["command", "cmd"]);
  if (command !== null) {
    return command;
  }
  const content = textValue(payload?.content);
  if (content !== null && content.length > 0) {
    return content;
  }
  const fallback = firstText(payload, ["event", "type"]);
  if (fallback !== null) {
    return fallback;
  }
  return item.kind.length > 0 ? item.kind : item.source;
}

function readRange(
  payload: Readonly<Record<string, unknown>> | null,
): string {
  if (payload === null) {
    return "";
  }
  const start = firstNumber(payload, ["start", "offset", "from", "line"]);
  const end = firstNumber(payload, ["end", "to"]);
  if (start === null && end === null) {
    return "";
  }
  if (start !== null && end !== null) {
    return ` [${start}..${end}]`;
  }
  return ` [${start ?? end}]`;
}

function errorItem(
  item: StreamItem,
  payload: Readonly<Record<string, unknown>> | null,
): boolean {
  const kind = token(item.kind);
  if (
    ERROR_KINDS.has(kind) ||
    kind.startsWith("error_") ||
    kind.endsWith("_error") ||
    kind.includes("failure")
  ) {
    return true;
  }
  if (payload === null) {
    return false;
  }
  if (truthyFlag(payload.is_error) || truthyFlag(payload.failed)) {
    return true;
  }
  if (truthyFlag(payload.error)) {
    return true;
  }
  const state = firstText(payload, ["status", "state", "severity", "level"]);
  if (state !== null && ERROR_STATES.has(token(state))) {
    return true;
  }
  const exitCode = firstNumber(payload, ["exit_code", "exitCode"]);
  if (exitCode !== null && exitCode !== 0) {
    return true;
  }
  return errorValuePresent(payload.error);
}

function truthyFlag(value: unknown): boolean {
  return value === true || value === "true" || value === 1;
}

function errorValuePresent(value: unknown): boolean {
  if (value === undefined || value === null || value === false) {
    return false;
  }
  if (typeof value === "string") {
    return value.length > 0;
  }
  if (typeof value === "number") {
    return value !== 0;
  }
  if (Array.isArray(value)) {
    return value.length > 0;
  }
  if (isRecord(value)) {
    return Object.keys(value).length > 0;
  }
  return true;
}

function readItem(
  item: StreamItem,
  payload: Readonly<Record<string, unknown>> | null,
): boolean {
  const kind = token(item.kind);
  if (
    READ_KINDS.has(kind) ||
    kind.startsWith("read_") ||
    kind.endsWith("_read")
  ) {
    return true;
  }
  if (payload === null) {
    return false;
  }
  const type = firstText(payload, ["type"]);
  if (type !== null) {
    const tokenType = token(type);
    if (
      READ_KINDS.has(tokenType) ||
      tokenType.startsWith("read_") ||
      tokenType.endsWith("_read")
    ) {
      return true;
    }
  }
  const tool = firstText(payload, ["tool_name", "name", "tool"]);
  return tool !== null && READ_TOOLS.has(token(tool));
}

function metadataFor(
  item: StreamItem,
  payload: Readonly<Record<string, unknown>> | null,
  sessionId: string,
  type: string,
): readonly StreamMetadataEntry[] {
  const values = new Map<string, string>();
  values.set("source", item.source);
  values.set("kind", item.kind);
  values.set("session", sessionId);
  values.set("type", type);
  if (payload !== null) {
    for (const [name, value] of Object.entries(payload)) {
      if (name === "summary" || values.has(name)) {
        continue;
      }
      values.set(name, displayValue(value));
    }
  }
  return [...values].map(([name, value]) => ({ name, value }));
}

function payloadObject(
  item: StreamItem,
): Readonly<Record<string, unknown>> | null {
  if (typeof item.payload_json !== "string") {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(item.payload_json);
    return isRecord(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function firstText(
  payload: Readonly<Record<string, unknown>> | null,
  keys: readonly string[],
): string | null {
  if (payload === null) {
    return null;
  }
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

function firstNumber(
  payload: Readonly<Record<string, unknown>>,
  keys: readonly string[],
): number | null {
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === "number" && Number.isFinite(value)) {
      return value;
    }
  }
  return null;
}

function textValue(value: unknown): string | null {
  if (typeof value === "string") {
    return value;
  }
  if (value === null || value === undefined) {
    return null;
  }
  if (Array.isArray(value)) {
    const parts = value
      .map((part) => textValue(part))
      .filter((part): part is string => part !== null && part.length > 0);
    return parts.length === 0 ? displayValue(value) : parts.join(" ");
  }
  if (isRecord(value)) {
    const text = firstText(value, [
      "message",
      "detail",
      "reason",
      "text",
      "summary",
    ]);
    if (text !== null) {
      return text;
    }
  }
  return displayValue(value);
}

function displayValue(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (
    typeof value === "number" ||
    typeof value === "boolean" ||
    typeof value === "bigint"
  ) {
    return String(value);
  }
  if (value === null) {
    return "null";
  }
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

function token(value: string): string {
  return value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_");
}

function capitalize(value: string): string {
  return value.length === 0 ? value : value[0]!.toUpperCase() + value.slice(1);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function requireRoot(value: HTMLElement | null | undefined): HTMLElement {
  if (
    value === null ||
    value === undefined ||
    typeof value.replaceChildren !== "function" ||
    typeof value.ownerDocument !== "object"
  ) {
    throw new TypeError("Stream view requires a DOM root element");
  }
  return value;
}

function defaultStreamRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new ReferenceError(
      "renderStream needs a root element when no document exists",
    );
  }
  const stream = document.querySelector("#stream, [data-stream]");
  if (stream !== null && typeof stream.replaceChildren === "function") {
    return stream as HTMLElement;
  }
  if (document.body !== null && typeof document.body.replaceChildren === "function") {
    return document.body;
  }
  throw new ReferenceError("No Stream host element was found");
}
