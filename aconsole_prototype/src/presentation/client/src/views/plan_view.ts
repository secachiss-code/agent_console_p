/**
 * Plan view: project the L0/L1 tracks of one plan snapshot.
 *
 * The view keeps three properties that the rest of the shell relies on:
 *
 * - every node is grouped by its canonical status, with accepted and
 *   superseded kept apart from the ordinary done/failed outcomes;
 * - node identity is the stable `node_id`, so reordering the snapshot never
 *   moves the focus to a different node;
 * - replacement pointers stay visible both on the superseded card and as a
 *   separate `replaces` edge in the projected graph.
 *
 * Rendering is O(V + E + sorting): nodes and edges are normalized once, sorted
 * by stable keys, and then split into status columns and L0/L1 tracks. The
 * focus branch is a linear walk over the same adjacency, so it adds O(V + E).
 */

export interface PlanNodeSnapshot {
  /** Stable id used by focus, edges, and replacement links. */
  readonly node_id?: string;
  readonly nodeId?: string;
  readonly id?: string;
  /** Human-facing stable key, normally `L0-...` or `L1-...`. */
  readonly node_key?: string;
  readonly nodeKey?: string;
  readonly key?: string;
  readonly level?: number | string;
  readonly status?: string;
  readonly title?: string;
  readonly parent_node_id?: string | null;
  readonly parentId?: string | null;
  readonly superseded_by_node_id?: string | null;
  readonly replacement_node_id?: string | null;
  readonly replaced_by?: string | null;
  readonly accepted_commit_oid?: string | null;
  readonly accepted_report_ref?: string | null;
  readonly attempts_used?: number;
  readonly max_attempts?: number;
}

export interface PlanEdgeSnapshot {
  readonly src_node_id?: string;
  readonly source_node_id?: string;
  readonly src?: string;
  readonly from?: string;
  readonly dst_node_id?: string;
  readonly target_node_id?: string;
  readonly dst?: string;
  readonly to?: string;
  readonly kind?: string;
}

export type PlanEdgeLike =
  | PlanEdgeSnapshot
  | readonly [string, string];

export interface PlanTopologySnapshot {
  readonly plan_id?: string;
  readonly title?: string;
  readonly phase?: string;
}

export interface PlanSnapshot {
  readonly plan_id?: string;
  readonly title?: string;
  readonly phase?: string;
  readonly topology?: PlanTopologySnapshot;
  readonly nodes: readonly PlanNodeSnapshot[];
  readonly edges?: readonly PlanEdgeLike[];
}

/** The selected target and every node on its target branch. */
export interface PlanFocusProjection {
  /** Resolved stable node id, or null when the requested focus is absent. */
  readonly focusId: string | null;
  readonly branch: ReadonlySet<string>;
  /** One root-to-target path, used by the Focus & Trace block. */
  readonly path: readonly string[];
}

const STATUS_ORDER = [
  "pending",
  "in_progress",
  "verifying",
  "blocked",
  "failed",
  "done",
  "accepted",
  "superseded",
  "cancelled",
] as const;

const STATUS_LABELS: Readonly<Record<string, string>> = {
  pending: "Pending",
  in_progress: "In progress",
  verifying: "Verifying",
  blocked: "Blocked",
  failed: "Failed",
  done: "Done",
  accepted: "Accepted",
  superseded: "Superseded",
  cancelled: "Cancelled",
  unknown: "Unknown",
};

const REPLACEMENT_KINDS = new Set([
  "replace",
  "replacement",
  "replaces",
  "supersede",
  "superseded",
]);

interface ProjectedNode {
  readonly id: string;
  readonly key: string;
  readonly level: number;
  readonly status: string;
  readonly title: string;
  readonly parentId: string | null;
  readonly replacementId: string | null;
  readonly acceptedOid: string | null;
  readonly acceptedReport: string | null;
  readonly attemptsUsed: number | null;
  readonly maxAttempts: number | null;
}

interface ProjectedEdge {
  readonly srcId: string;
  readonly dstId: string;
  readonly kind: string;
  readonly order: number;
}

interface Projection {
  readonly planId: string | null;
  readonly title: string;
  readonly phase: string | null;
  readonly nodes: readonly ProjectedNode[];
  readonly edges: readonly ProjectedEdge[];
  readonly byId: ReadonlyMap<string, ProjectedNode>;
  readonly byKey: ReadonlyMap<string, ProjectedNode>;
  readonly byStatus: ReadonlyMap<string, readonly ProjectedNode[]>;
  readonly replacementsByTarget: ReadonlyMap<
    string,
    readonly ProjectedNode[]
  >;
}

type RawRecord = Readonly<Record<string, unknown>>;

/**
 * Render the plan into an explicit root, or into `#plan`/`[data-plan]`.
 *
 * The contract entry point accepts the snapshot and the stable focus id. A
 * missing or unknown focus is rendered as "no focus" rather than silently
 * selecting the first node.
 */
export function renderPlan(
  plan: PlanSnapshot,
  focus: string | null,
  root?: HTMLElement | null,
): void {
  renderProjection(requireRoot(root ?? defaultPlanRoot()), plan, focus);
}

/**
 * Apply the snippet rule for the displayed status style.
 *
 * Accepted remains a first-class style instead of being folded into done.
 */
export function statusStyle(status: string): string {
  const canonical = canonicalStatus(status);
  return canonical === "accepted" ? "accepted" : canonical;
}

/** Return the stable ids on the focus branch, sorted by level and key. */
export function focusBranch(
  plan: PlanSnapshot,
  focus: string | null,
): readonly string[] {
  const projection = projectSnapshot(plan);
  return sortBranch(projection, resolveFocus(projection, focus).branch);
}

/** Resolve one focus request against a snapshot without touching the DOM. */
export function projectFocus(
  plan: PlanSnapshot,
  focus: string | null,
): PlanFocusProjection {
  return resolveFocus(projectSnapshot(plan), focus);
}

/**
 * Interactive Plan panel bound to its root element.
 *
 * A caller can re-render an updated snapshot without repeating the focus id;
 * the last stable id is retained when it still exists. Clicking or pressing
 * Enter/Space on a node updates the same focus and highlights its target
 * branch. Unknown ids are rejected and leave the current focus untouched.
 */
export class PlanView {
  private readonly root: HTMLElement;

  private plan: PlanSnapshot | null = null;

  private focusId: string | null = null;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
    const eventRoot = this.root as HTMLElement & {
      addEventListener?: (
        type: string,
        listener: (event: Event) => void,
      ) => void;
    };
    if (typeof eventRoot.addEventListener === "function") {
      eventRoot.addEventListener("click", this.activateFromEvent);
      eventRoot.addEventListener("keydown", this.activateFromKey);
    }
  }

  /** The stable id that currently owns the focus, if any. */
  get focusedId(): string | null {
    return this.focusId;
  }

  /** Alias for consumers that name the selection after the node id. */
  get focusedNodeId(): string | null {
    return this.focusId;
  }

  get snapshot(): PlanSnapshot | null {
    return this.plan;
  }

  /** Replace the panel with a new snapshot and, optionally, a new focus. */
  renderPlan(
    plan: PlanSnapshot,
    focus: string | null = this.focusId,
  ): void {
    this.plan = plan;
    const projection = projectSnapshot(plan);
    const resolved = resolveFocus(projection, focus);
    this.focusId = resolved.focusId;
    renderResolved(this.root, projection, resolved);
  }

  /** Short alias matching the other panel renderers. */
  render(plan: PlanSnapshot, focus: string | null = this.focusId): void {
    this.renderPlan(plan, focus);
  }

  /**
   * Select a node by stable id (or by unique stable key).
   *
   * Returns false and keeps the previous focus for an unknown or empty id.
   */
  select(nodeId: string | null): boolean {
    if (nodeId === null) {
      this.focusId = null;
      if (this.plan !== null) {
        this.renderPlan(this.plan, null);
      }
      return true;
    }
    if (this.plan === null) {
      this.focusId = nodeId;
      return true;
    }
    const projection = projectSnapshot(this.plan);
    const target =
      projection.byId.get(nodeId) ?? projection.byKey.get(nodeId) ?? null;
    if (target === null) {
      return false;
    }
    this.focusId = target.id;
    renderResolved(this.root, projection, resolveFocus(projection, target.id));
    return true;
  }

  /** Alias used by Focus & Trace callers. */
  focusNode(nodeId: string | null): boolean {
    return this.select(nodeId);
  }

  private readonly activateFromEvent = (event: Event): void => {
    const nodeId = nodeIdFromTarget(event.target);
    if (nodeId !== null) {
      this.select(nodeId);
    }
  };

  private readonly activateFromKey = (event: Event): void => {
    const keyboard = event as KeyboardEvent;
    if (
      keyboard.key !== "Enter" &&
      keyboard.key !== " " &&
      keyboard.key !== "Spacebar"
    ) {
      return;
    }
    const nodeId = nodeIdFromTarget(event.target);
    if (nodeId === null) {
      return;
    }
    if (typeof keyboard.preventDefault === "function") {
      keyboard.preventDefault();
    }
    this.select(nodeId);
  };
}

function renderProjection(
  root: HTMLElement,
  plan: PlanSnapshot,
  focus: string | null,
): void {
  const projection = projectSnapshot(plan);
  renderResolved(root, projection, resolveFocus(projection, focus));
}

function renderResolved(
  root: HTMLElement,
  projection: Projection,
  focus: PlanFocusProjection,
): void {
  const target = requireRoot(root);
  const owner = target.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Plan root must belong to a document");
  }

  const rootData = target.dataset as
    | Record<string, string>
    | undefined;
  if (rootData !== undefined) {
    rootData["view"] = "plan";
    rootData["planId"] = projection.planId ?? "";
    if (projection.phase !== null) {
      rootData["phase"] = projection.phase;
    }
  }

  const header = headerNode(owner, projection, focus);
  const columns = columnsNode(owner, projection, focus);
  const graph = graphNode(owner, projection, focus);
  target.replaceChildren(header, columns, graph);
}

function headerNode(
  owner: Document,
  projection: Projection,
  focus: PlanFocusProjection,
): HTMLElement {
  const header = element(owner, "header", "plan-header");
  const title = element(owner, "h2", "plan-title");
  title.textContent = projection.title;
  header.append(title);
  if (projection.phase !== null) {
    const phase = element(owner, "span", "plan-phase");
    phase.dataset.phase = projection.phase;
    phase.textContent = projection.phase;
    header.append(phase);
  }

  const focusLine = element(owner, "p", "plan-focus");
  const target =
    focus.focusId === null ? null : projection.byId.get(focus.focusId) ?? null;
  if (target === null) {
    focusLine.className = "plan-focus plan-focus-empty";
    focusLine.textContent = "Focus: none";
  } else {
    focusLine.dataset.focusId = target.id;
    focusLine.dataset.focusKey = target.key;
    focusLine.textContent = `Focus: ${target.key}`;
    const trace = element(owner, "ol", "plan-focus-trace");
    for (const id of focus.path) {
      const step = projection.byId.get(id);
      if (step === undefined) {
        continue;
      }
      const item = element(owner, "li", "plan-focus-step");
      item.dataset.nodeId = step.id;
      item.dataset.nodeKey = step.key;
      if (step.id === target.id) {
        item.className = "plan-focus-step plan-focus-target";
      }
      item.textContent = step.key;
      trace.append(item);
    }
    header.append(focusLine, trace);
    return header;
  }
  header.append(focusLine);
  return header;
}

function columnsNode(
  owner: Document,
  projection: Projection,
  focus: PlanFocusProjection,
): HTMLElement {
  const columns = element(owner, "div", "plan-columns");
  for (const status of statusColumns(projection)) {
    const column = element(
      owner,
      "section",
      `plan-column plan-column-${status}`,
    );
    column.dataset.status = status;
    const nodes = projection.byStatus.get(status) ?? [];
    column.dataset.count = String(nodes.length);

    const heading = element(owner, "h3", "plan-column-title");
    heading.textContent = `${labelFor(status)} ${nodes.length}`;
    heading.dataset.status = status;
    column.append(heading);

    const byLevel = new Map<number, ProjectedNode[]>();
    for (const node of nodes) {
      const group = byLevel.get(node.level);
      if (group === undefined) {
        byLevel.set(node.level, [node]);
      } else {
        group.push(node);
      }
    }
    for (const level of trackLevels(nodes)) {
      const track = element(owner, "section", "plan-track");
      track.dataset.level = String(level);
      const trackTitle = element(owner, "h4", "plan-track-title");
      trackTitle.textContent = `L${level}`;
      const list = element(owner, "ul", "plan-node-list");
      for (const node of byLevel.get(level) ?? []) {
        list.append(nodeNode(owner, node, projection, focus));
      }
      track.append(trackTitle, list);
      column.append(track);
    }
    columns.append(column);
  }
  return columns;
}

function nodeNode(
  owner: Document,
  node: ProjectedNode,
  projection: Projection,
  focus: PlanFocusProjection,
): HTMLElement {
  const style = statusStyle(node.status);
  const classes = ["plan-node", `plan-node-${style}`];
  const isTarget = focus.focusId === node.id;
  const inBranch = focus.branch.has(node.id);
  if (isTarget) {
    classes.push("focus-target");
  } else if (inBranch) {
    classes.push("focus-branch");
  }

  const item = element(owner, "li", classes.join(" "));
  item.dataset.nodeId = node.id;
  item.dataset.nodeKey = node.key;
  item.dataset.status = style;
  item.dataset.level = String(node.level);
  item.tabIndex = 0;
  if (isTarget) {
    item.dataset.focus = "true";
    attribute(item, "aria-current", "true");
  } else if (inBranch) {
    item.dataset.inFocus = "true";
  }

  const top = element(owner, "div", "plan-node-head");
  const key = element(owner, "span", "plan-node-key");
  key.textContent = node.key;
  const badge = element(owner, "span", `plan-status plan-status-${style}`);
  badge.dataset.status = style;
  badge.textContent = labelFor(style);
  top.append(key, badge);
  if (node.title.length > 0 && node.title !== node.key) {
    const title = element(owner, "span", "plan-node-title");
    title.textContent = node.title;
    top.append(title);
  }
  item.append(top);

  if (node.attemptsUsed !== null) {
    const attempts = element(owner, "span", "plan-node-attempts");
    attempts.textContent =
      node.maxAttempts === null
        ? `attempts ${node.attemptsUsed}`
        : `attempts ${node.attemptsUsed}/${node.maxAttempts}`;
    item.append(attempts);
  }

  if (node.status === "accepted") {
    const outcome = element(owner, "div", "plan-outcome plan-outcome-accepted");
    outcome.dataset.outcome = "accepted";
    const parts = ["manual accepted"];
    if (node.acceptedOid !== null) {
      parts.push(`commit ${node.acceptedOid}`);
    }
    if (node.acceptedReport !== null) {
      parts.push(`report ${node.acceptedReport}`);
    }
    outcome.textContent = parts.join(" · ");
    item.append(outcome);
  } else if (node.status === "superseded") {
    const outcome = element(
      owner,
      "div",
      "plan-outcome plan-outcome-superseded",
    );
    outcome.dataset.outcome = "superseded";
    const replacement =
      node.replacementId === null
        ? null
        : projection.byId.get(node.replacementId) ??
          projection.byKey.get(node.replacementId) ??
          null;
    outcome.textContent = `superseded by ${
      replacement?.key ?? node.replacementId ?? "unknown"
    }`;
    item.append(outcome);
    if (node.replacementId !== null) {
      item.append(replacementLink(owner, node, replacement));
    }
  }

  const replaced = replacedNodes(projection, node.id);
  if (replaced.length > 0) {
    const note = element(owner, "div", "plan-replaced-by");
    for (const old of replaced) {
      const link = element(owner, "a", "plan-replaced-link");
      link.dataset.replacesId = old.id;
      link.dataset.replacedById = node.id;
      link.textContent = `replaces ${old.key}`;
      note.append(link);
    }
    item.append(note);
  }

  return item;
}

function replacementLink(
  owner: Document,
  node: ProjectedNode,
  replacement: ProjectedNode | null,
): HTMLElement {
  const link = element(owner, "a", "plan-replacement-link");
  link.dataset.replacementFor = node.id;
  link.dataset.replacementId = node.replacementId ?? "";
  if (replacement !== null) {
    link.dataset.replacementKey = replacement.key;
  }
  link.textContent = `replace with ${replacement?.key ?? node.replacementId}`;
  (link as HTMLAnchorElement).href =
    `#${encodeURIComponent(node.replacementId ?? "")}`;
  return link;
}

function graphNode(
  owner: Document,
  projection: Projection,
  focus: PlanFocusProjection,
): HTMLElement {
  const graph = element(owner, "section", "plan-graph");
  graph.dataset.edgeCount = String(projection.edges.length);
  const title = element(owner, "h3", "plan-graph-title");
  title.textContent = "Graph";
  const list = element(owner, "ul", "plan-edges");

  for (const edge of projection.edges) {
    const source = projection.byId.get(edge.srcId);
    const destination = projection.byId.get(edge.dstId);
    const classes = ["plan-edge", `plan-edge-${edge.kind}`];
    const inBranch =
      focus.branch.has(edge.srcId) && focus.branch.has(edge.dstId);
    if (inBranch) {
      classes.push("focus-branch");
    }
    const item = element(owner, "li", classes.join(" "));
    item.dataset.edgeId = `${edge.srcId}->${edge.dstId}:${edge.kind}`;
    item.dataset.srcNodeId = edge.srcId;
    item.dataset.dstNodeId = edge.dstId;
    item.dataset.kind = edge.kind;
    if (inBranch) {
      item.dataset.inFocus = "true";
    }
    if (edge.kind === "replaces") {
      item.dataset.replacement = "true";
    }
    const kind = element(owner, "span", "plan-edge-kind");
    kind.textContent = edge.kind;
    const path = element(owner, "span", "plan-edge-path");
    path.textContent = `${source?.key ?? edge.srcId} → ${
      destination?.key ?? edge.dstId
    }`;
    item.append(kind, path);
    list.append(item);
  }

  graph.append(title, list);
  return graph;
}

function projectSnapshot(plan: PlanSnapshot): Projection {
  const planRecord = asRecord(plan);
  const topology =
    planRecord === null ? null : asRecord(planRecord["topology"]);
  const planId =
    firstText(planRecord, ["plan_id", "planId", "id"]) ??
    firstText(topology, ["plan_id", "planId", "id"]);
  const title =
    firstText(planRecord, ["title", "name"]) ??
    firstText(topology, ["title", "name"]) ??
    planId ??
    "Plan";
  const phase =
    firstText(planRecord, ["phase"]) ?? firstText(topology, ["phase"]);

  const byId = new Map<string, ProjectedNode>();
  const byKey = new Map<string, ProjectedNode>();
  const nodes: ProjectedNode[] = [];
  const rawNodes = Array.isArray(plan.nodes) ? plan.nodes : [];
  for (const raw of rawNodes) {
    const node = normalizeNode(raw);
    if (node === null || byId.has(node.id)) {
      continue;
    }
    nodes.push(node);
    byId.set(node.id, node);
    if (!byKey.has(node.key)) {
      byKey.set(node.key, node);
    }
  }

  const edges: ProjectedEdge[] = [];
  const seen = new Set<string>();
  const rawEdges = Array.isArray(plan.edges) ? plan.edges : [];
  let order = 0;
  for (const raw of rawEdges) {
    const edge = normalizeEdge(raw, byId, byKey, order);
    order += 1;
    if (edge === null || seen.has(edgeKey(edge))) {
      continue;
    }
    seen.add(edgeKey(edge));
    edges.push(edge);
  }

  for (const node of nodes) {
    if (node.replacementId === null) {
      continue;
    }
    const replacement =
      byId.get(node.replacementId) ?? byKey.get(node.replacementId) ?? null;
    if (replacement === null) {
      continue;
    }
    const edge: ProjectedEdge = {
      srcId: node.id,
      dstId: replacement.id,
      kind: "replaces",
      order,
    };
    order += 1;
    if (seen.has(edgeKey(edge))) {
      continue;
    }
    seen.add(edgeKey(edge));
    edges.push(edge);
  }
  edges.sort(compareEdges);

  const statusGroups = new Map<string, ProjectedNode[]>();
  const replacementsByTarget = new Map<string, ProjectedNode[]>();
  for (const node of nodes) {
    const group = statusGroups.get(node.status);
    if (group === undefined) {
      statusGroups.set(node.status, [node]);
    } else {
      group.push(node);
    }
    if (node.replacementId !== null) {
      const replacements = replacementsByTarget.get(node.replacementId);
      if (replacements === undefined) {
        replacementsByTarget.set(node.replacementId, [node]);
      } else {
        replacements.push(node);
      }
    }
  }
  for (const group of statusGroups.values()) {
    group.sort(compareNodes);
  }

  return {
    planId,
    title,
    phase,
    nodes,
    edges,
    byId,
    byKey,
    byStatus: statusGroups,
    replacementsByTarget,
  };
}

function normalizeNode(raw: PlanNodeSnapshot): ProjectedNode | null {
  const record = asRecord(raw);
  if (record === null) {
    return null;
  }
  const id = firstText(record, [
    "node_id",
    "nodeId",
    "id",
    "node_key",
    "nodeKey",
    "key",
  ]);
  if (id === null) {
    return null;
  }
  const key =
    firstText(record, ["node_key", "nodeKey", "key"]) ?? id;
  return {
    id,
    key,
    level: levelOf(record, key),
    status: statusStyle(firstText(record, ["status", "state"]) ?? "unknown"),
    title: firstText(record, ["title", "summary", "description"]) ?? key,
    parentId: nullableText(record, [
      "parent_node_id",
      "parentNodeId",
      "parent_id",
      "parentId",
    ]),
    replacementId: nullableText(record, [
      "superseded_by_node_id",
      "supersededByNodeId",
      "replacement_node_id",
      "replacementNodeId",
      "replacement_id",
      "replacementId",
      "replaced_by",
      "replacedBy",
    ]),
    acceptedOid: nullableText(record, [
      "accepted_commit_oid",
      "acceptedCommitOid",
      "commit_oid",
      "commitOid",
    ]),
    acceptedReport: nullableText(record, [
      "accepted_report_ref",
      "acceptedReportRef",
      "report_ref",
      "reportRef",
    ]),
    attemptsUsed: numberField(record, [
      "attempts_used",
      "attemptsUsed",
      "attempts",
    ]),
    maxAttempts: numberField(record, ["max_attempts", "maxAttempts"]),
  };
}

function normalizeEdge(
  raw: PlanEdgeLike,
  byId: ReadonlyMap<string, ProjectedNode>,
  byKey: ReadonlyMap<string, ProjectedNode>,
  order: number,
): ProjectedEdge | null {
  let src: string | null = null;
  let dst: string | null = null;
  let kind = "blocks";
  if (Array.isArray(raw)) {
    const pair = raw as readonly unknown[];
    src = textValue(pair[0]);
    dst = textValue(pair[1]);
  } else {
    const record = asRecord(raw);
    if (record === null) {
      return null;
    }
    src = firstText(record, [
      "src_node_id",
      "srcNodeId",
      "source_node_id",
      "sourceNodeId",
      "src",
      "source",
      "from_node_id",
      "fromNodeId",
      "from",
    ]);
    dst = firstText(record, [
      "dst_node_id",
      "dstNodeId",
      "target_node_id",
      "targetNodeId",
      "dst",
      "target",
      "to_node_id",
      "toNodeId",
      "to",
    ]);
    kind = firstText(record, ["kind", "type"]) ?? "blocks";
  }
  if (src === null || dst === null) {
    return null;
  }
  return {
    srcId: resolveReference(src, byId, byKey),
    dstId: resolveReference(dst, byId, byKey),
    kind: edgeKind(kind),
    order,
  };
}

function resolveFocus(
  projection: Projection,
  focus: string | null,
): PlanFocusProjection {
  if (focus === null || focus.length === 0) {
    return { focusId: null, branch: new Set<string>(), path: [] };
  }
  const target =
    projection.byId.get(focus) ?? projection.byKey.get(focus) ?? null;
  if (target === null) {
    return { focusId: null, branch: new Set<string>(), path: [] };
  }

  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  for (const edge of projection.edges) {
    pushAdjacent(incoming, edge.dstId, edge.srcId);
    pushAdjacent(outgoing, edge.srcId, edge.dstId);
  }
  const children = new Map<string, string[]>();
  for (const node of projection.nodes) {
    if (node.parentId !== null) {
      pushAdjacent(children, node.parentId, node.id);
    }
  }

  const ancestors = new Set<string>();
  const up = [target.id];
  while (up.length > 0) {
    const current = up.pop()!;
    const parent = projection.byId.get(current)?.parentId ?? null;
    if (parent !== null && !ancestors.has(parent)) {
      ancestors.add(parent);
      up.push(parent);
    }
    for (const predecessor of incoming.get(current) ?? []) {
      if (!ancestors.has(predecessor)) {
        ancestors.add(predecessor);
        up.push(predecessor);
      }
    }
  }

  const descendants = new Set<string>();
  const down = [target.id];
  while (down.length > 0) {
    const current = down.pop()!;
    for (const successor of outgoing.get(current) ?? []) {
      if (!descendants.has(successor)) {
        descendants.add(successor);
        down.push(successor);
      }
    }
    for (const child of children.get(current) ?? []) {
      if (!descendants.has(child)) {
        descendants.add(child);
        down.push(child);
      }
    }
  }

  const branch = new Set<string>([target.id, ...ancestors, ...descendants]);
  // A superseded target and its replacement belong to the same branch, so
  // the replacement edge and both cards stay visible while either is focused.
  for (let pass = 0; pass < 2; pass += 1) {
    for (const node of projection.nodes) {
      if (node.replacementId === null) {
        continue;
      }
      if (!branch.has(node.id) && !branch.has(node.replacementId)) {
        continue;
      }
      branch.add(node.id);
      branch.add(node.replacementId);
    }
  }

  const path: string[] = [];
  const visited = new Set<string>();
  let current: string | null = target.id;
  while (current !== null && !visited.has(current)) {
    visited.add(current);
    path.push(current);
    const node = projection.byId.get(current);
    const parent = node?.parentId ?? null;
    if (parent !== null && ancestors.has(parent)) {
      current = parent;
      continue;
    }
    const predecessors: readonly string[] = incoming.get(current) ?? [];
    let predecessor: string | null = null;
    for (const id of predecessors) {
      if (ancestors.has(id)) {
        predecessor = id;
        break;
      }
    }
    current = predecessor;
  }
  path.reverse();

  return { focusId: target.id, branch, path };
}

function statusColumns(projection: Projection): readonly string[] {
  const known: string[] = [...STATUS_ORDER];
  const unknown = projection.nodes
    .map((node) => node.status)
    .filter((status) => !known.includes(status));
  unknown.sort(compareText);
  return [...known, ...new Set(unknown)];
}

function trackLevels(nodes: readonly ProjectedNode[]): readonly number[] {
  const levels = new Set<number>([0, 1]);
  for (const node of nodes) {
    levels.add(node.level);
  }
  return [...levels].sort((left, right) => left - right);
}

function sortBranch(
  projection: Projection,
  branch: ReadonlySet<string>,
): readonly string[] {
  return [...branch]
    .map((id) => projection.byId.get(id))
    .filter((node): node is ProjectedNode => node !== undefined)
    .sort(compareNodes)
    .map((node) => node.id);
}

function replacedNodes(
  projection: Projection,
  replacementId: string,
): readonly ProjectedNode[] {
  return projection.replacementsByTarget.get(replacementId) ?? [];
}

function labelFor(status: string): string {
  return STATUS_LABELS[status] ?? status;
}

function levelOf(record: RawRecord, key: string): number {
  const value = record["level"];
  if (typeof value === "number" && Number.isFinite(value)) {
    return Math.trunc(value);
  }
  if (typeof value === "string") {
    const match = /^(?:l|level)?\s*(\d+)$/i.exec(value.trim());
    if (match !== null) {
      return Number.parseInt(match[1]!, 10);
    }
  }
  const keyMatch = /^l(\d+)(?:[-_]|$)/i.exec(key);
  if (keyMatch !== null) {
    return Number.parseInt(keyMatch[1]!, 10);
  }
  return 1;
}

function canonicalStatus(value: string): string {
  const normalized = token(value);
  switch (normalized) {
    case "complete":
    case "completed":
    case "success":
    case "succeeded":
      return "done";
    case "canceled":
      return "cancelled";
    case "manual_accepted":
    case "manually_accepted":
      return "accepted";
    case "replace":
    case "replaced":
    case "replacement":
    case "supersede":
      return "superseded";
    default:
      return normalized.length > 0 ? normalized : "unknown";
  }
}

function edgeKind(value: string): string {
  const normalized = token(value);
  if (normalized.length === 0) {
    return "blocks";
  }
  return REPLACEMENT_KINDS.has(normalized) ? "replaces" : normalized;
}

function token(value: string): string {
  return value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_");
}

function resolveReference(
  reference: string,
  byId: ReadonlyMap<string, ProjectedNode>,
  byKey: ReadonlyMap<string, ProjectedNode>,
): string {
  if (byId.has(reference)) {
    return reference;
  }
  return byKey.get(reference)?.id ?? reference;
}

function edgeKey(edge: ProjectedEdge): string {
  return `${edge.kind}\u0000${edge.srcId}\u0000${edge.dstId}`;
}

function compareNodes(left: ProjectedNode, right: ProjectedNode): number {
  return (
    compareText(left.key, right.key) ||
    compareText(left.id, right.id) ||
    left.level - right.level
  );
}

function compareEdges(left: ProjectedEdge, right: ProjectedEdge): number {
  return (
    compareText(left.srcId, right.srcId) ||
    compareText(left.dstId, right.dstId) ||
    compareText(left.kind, right.kind) ||
    left.order - right.order
  );
}

function compareText(left: string, right: string): number {
  if (left === right) {
    return 0;
  }
  return left < right ? -1 : 1;
}

function pushAdjacent(
  adjacency: Map<string, string[]>,
  key: string,
  value: string,
): void {
  const items = adjacency.get(key);
  if (items === undefined) {
    adjacency.set(key, [value]);
    return;
  }
  if (!items.includes(value)) {
    items.push(value);
  }
}

function element(owner: Document, tag: string, className: string): HTMLElement {
  const node = owner.createElement(tag);
  node.className = className;
  return node;
}

function attribute(node: HTMLElement, name: string, value: string): void {
  const target = node as HTMLElement & {
    setAttribute?: (attributeName: string, attributeValue: string) => void;
  };
  if (typeof target.setAttribute === "function") {
    target.setAttribute(name, value);
  }
}

function nodeIdFromTarget(target: EventTarget | null): string | null {
  let current = target as
    | (EventTarget & {
        dataset?: Readonly<Record<string, string | undefined>>;
        parentElement?: HTMLElement | null;
      })
    | null;
  while (current !== null) {
    const nodeId = current.dataset?.["nodeId"];
    if (typeof nodeId === "string" && nodeId.length > 0) {
      return nodeId;
    }
    current = current.parentElement ?? null;
  }
  return null;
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

function nullableText(
  value: RawRecord,
  names: readonly string[],
): string | null {
  for (const name of names) {
    if (!(name in value)) {
      continue;
    }
    const field = value[name];
    if (field === null) {
      return null;
    }
    if (typeof field === "string" && field.length > 0) {
      return field;
    }
  }
  return null;
}

function numberField(value: RawRecord, names: readonly string[]): number | null {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "number" && Number.isFinite(field)) {
      return field;
    }
    if (typeof field === "string" && /^\d+$/.test(field.trim())) {
      return Number.parseInt(field, 10);
    }
  }
  return null;
}

function textValue(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function asRecord(value: unknown): RawRecord | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as RawRecord)
    : null;
}

function requireRoot(value: HTMLElement | null | undefined): HTMLElement {
  if (
    value === null ||
    value === undefined ||
    typeof value.replaceChildren !== "function" ||
    typeof value.ownerDocument !== "object"
  ) {
    throw new TypeError("Plan view requires a DOM root element");
  }
  return value;
}

function defaultPlanRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new ReferenceError(
      "renderPlan needs a root element when no document exists",
    );
  }
  const plan = document.querySelector("#plan, [data-plan]");
  if (plan !== null && typeof plan.replaceChildren === "function") {
    return plan as HTMLElement;
  }
  if (
    document.body !== null &&
    typeof document.body.replaceChildren === "function"
  ) {
    return document.body;
  }
  throw new ReferenceError("No Plan host element was found");
}
