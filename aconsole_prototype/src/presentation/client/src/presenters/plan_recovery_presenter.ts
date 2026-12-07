/**
 * Manual recovery for one exhausted plan node.
 *
 * W24 sits between the accepted/superseded cards of W10 and the two application
 * boundaries H06/H07. It exposes the two legal operator exits only while the
 * node still has no remaining attempt, sends exactly one RPC for the selected
 * exit, and re-reads the plan snapshot after a successful command so the card
 * shows the committed status instead of an optimistic guess.
 *
 * The two exits are deliberately different commands:
 *
 * - accepted sends `node.acceptCommit` with the exact commit OID and report ref;
 * - superseded sends `node.supersede` with the replacement node id.
 *
 * A refusal leaves the previous snapshot and the stored attempt history in
 * place. A late response for a card that was already replaced by a newer
 * gesture is ignored, so it cannot close or overwrite the new card.
 */

import type {
  AcceptCommitParams,
  SupersedeParams,
} from "../contracts/command";
import type { PlanSnapshot } from "../views/plan_view";

/** The accepted exit registered by H06. */
export const ACCEPT_COMMIT_METHOD = "node.acceptCommit" as const;

/** The replacement exit registered by H07. */
export const SUPERSEDE_METHOD = "node.supersede" as const;

export type RecoveryMethod =
  | typeof ACCEPT_COMMIT_METHOD
  | typeof SUPERSEDE_METHOD;

export type RecoveryKind = "accepted" | "superseded";

export type RecoveryStatus = RecoveryKind | "rejected" | "failed";

/** One accepted choice as named by the W24 contract. */
export interface AcceptedRecoveryChoice {
  readonly outcome: "accepted";
  readonly commitOid: string;
  readonly reportRef: string;
}

/** One superseded choice as named by the W24 contract. */
export interface SupersededRecoveryChoice {
  readonly outcome: "superseded";
  readonly replacementNodeId: string;
  readonly replacementLevel?: number;
  readonly replacementPaths?: readonly string[];
  readonly replacementParentKey?: string | null;
}

/**
 * A permissive runtime shape for recovery choices.
 *
 * The canonical names are `outcome`, `commitOid`, `reportRef`, and
 * `replacementNodeId`. Snake_case spellings are accepted as well because a
 * decoded RPC receipt or a synthetic fixture may use them.
 */
export interface RecoveryChoiceLike {
  readonly [key: string]: unknown;
}

export type RecoveryChoice =
  | AcceptedRecoveryChoice
  | SupersededRecoveryChoice
  | RecoveryChoiceLike;

/** The part of `WsClient` used by this presenter. */
export interface RecoveryRpc {
  request(
    method: string,
    params?: Readonly<Record<string, unknown>>,
  ): Promise<unknown>;
}

/** A snapshot lookup supplied by the shell. */
export type SnapshotLoader = (
  projectId?: string | null,
) => unknown | Promise<unknown>;

/** A snapshot lookup object with any of the conventional method names. */
export interface SnapshotSourceObject {
  readonly get?: SnapshotLoader;
  readonly load?: SnapshotLoader;
  readonly read?: SnapshotLoader;
  readonly refresh?: SnapshotLoader;
  readonly takeSnapshot?: SnapshotLoader;
  readonly fetch?: SnapshotLoader;
  readonly query?: SnapshotLoader;
  readonly snapshot?: SnapshotLoader;
}

export type SnapshotSource =
  | SnapshotLoader
  | SnapshotSourceObject
  | PlanSnapshot
  | null;

/** The part of W10's `PlanView` used after a recovery. */
export interface PlanRecoveryView {
  readonly focusedId?: string | null;
  readonly snapshot?: PlanSnapshot | null;
  renderPlan?(plan: PlanSnapshot, focus?: string | null): void;
  render?(plan: PlanSnapshot, focus?: string | null): void;
  applySnapshot?(plan: PlanSnapshot): void;
  update?(plan: PlanSnapshot): void;
  show?(plan: PlanSnapshot): void;
  select?(nodeId: string | null): boolean;
}

export type PlanTarget =
  | PlanRecoveryView
  | ((plan: PlanSnapshot, focus?: string | null) => void)
  | null;

export interface PlanRecoveryPresenterDependencies {
  readonly rpc?: RecoveryRpc | null;
  readonly client?: RecoveryRpc | null;
  readonly transport?: RecoveryRpc | null;
  readonly ws?: RecoveryRpc | null;
  readonly snapshots?: SnapshotSource;
  readonly snapshot?: SnapshotSource;
  readonly snapshotSource?: SnapshotSource;
  readonly loadSnapshot?: SnapshotSource;
  readonly reload?: SnapshotSource;
  readonly fetchSnapshot?: SnapshotSource;
  readonly plan?: PlanTarget;
  readonly view?: PlanTarget;
  readonly planView?: PlanTarget;
  readonly target?: PlanTarget;
  readonly renderPlan?: PlanTarget;
  readonly projectId?: string | null;
  readonly project_id?: string | null;
  readonly store?: unknown;
  readonly maxAttempts?: number | null;
  readonly max_attempts?: number | null;
  readonly acceptCommit?: RecoveryPort | null;
  readonly supersede?: RecoveryPort | null;
  readonly applyRecovery?: RecoveryApplyPort | null;
  readonly [key: string]: unknown;
}

export type RecoveryPort = (
  nodeId: string,
  params: AcceptCommitParams | SupersedeParams,
) => Promise<unknown>;

export type RecoveryApplyPort = (
  nodeId: string,
  outcome: RecoveryKind,
  evidence: AcceptCommitParams | SupersedeParams,
) => Promise<unknown>;

/** One action the exhausted card offers. */
export interface RecoveryOption {
  readonly outcome: RecoveryKind;
  readonly kind: RecoveryKind;
  readonly label: string;
  readonly enabled: boolean;
  readonly available: boolean;
  readonly disabled: boolean;
  readonly reason: string | null;
  readonly requires: readonly string[];
  readonly requiresCommitOid: boolean;
  readonly requiresReportRef: boolean;
  readonly requiresReplacementNodeId: boolean;
}

export interface RecoveryAvailability {
  readonly nodeId: string;
  readonly found: boolean;
  readonly status: string | null;
  readonly attemptsUsed: number | null;
  readonly maxAttempts: number | null;
  readonly exhausted: boolean;
  readonly canAccept: boolean;
  readonly canSupersede: boolean;
  readonly options: readonly RecoveryOption[];
}

/** One completed or refused recovery gesture. */
export interface RecoveryOutcome {
  readonly status: RecoveryStatus;
  readonly kind: RecoveryKind;
  readonly nodeId: string;
  readonly method: RecoveryMethod;
  readonly params: AcceptCommitParams | SupersedeParams;
  readonly receipt: unknown;
  readonly snapshot: PlanSnapshot | null;
  readonly reason: string | null;
  readonly message: string | null;
  readonly error: unknown;
  readonly completed: boolean;
}

export type NormalizedRecoveryChoice =
  | {
      readonly kind: "accepted";
      readonly method: typeof ACCEPT_COMMIT_METHOD;
      readonly params: AcceptCommitParams;
      readonly key: string;
    }
  | {
      readonly kind: "superseded";
      readonly method: typeof SUPERSEDE_METHOD;
      readonly params: SupersedeParams;
      readonly key: string;
    };

interface ResolvedDependencies {
  readonly rpc: RecoveryRpc | null;
  readonly snapshotSource: SnapshotSource;
  readonly planTarget: PlanTarget;
  readonly projectId: string | null;
  readonly store: unknown;
  readonly maxAttempts: number | null;
  readonly acceptPort: RecoveryPort | null;
  readonly supersedePort: RecoveryPort | null;
  readonly applyPort: RecoveryApplyPort | null;
}

interface PendingGesture {
  readonly token: number;
  readonly key: string;
  readonly promise: Promise<void>;
}

const DEFAULT_MAX_ATTEMPTS = 4;
const RESOLVED_STATUSES = new Set([
  "accepted",
  "superseded",
  "done",
  "failed_final",
  "cancelled",
]);

/**
 * Drive the manual accepted/superseded decision from the exhausted card.
 *
 * `recover` is the contract entry point. It resolves after a server refusal as
 * well, so the card can stay open with a diagnostic. Invalid arguments are a
 * programming error and reject before any RPC is sent.
 */
export class PlanRecoveryPresenter {
  private readonly rpc: RecoveryRpc | null;

  private readonly snapshotSource: SnapshotSource;

  private readonly planTarget: PlanTarget;

  private readonly projectId: string | null;

  private readonly store: unknown;

  private readonly defaultMaxAttempts: number | null;

  private readonly acceptPort: RecoveryPort | null;

  private readonly supersedePort: RecoveryPort | null;

  private readonly applyPort: RecoveryApplyPort | null;

  private readonly pendingByNode = new Map<string, PendingGesture>();

  private readonly currentByNode = new Map<string, number>();

  private readonly outcomesByNode = new Map<string, RecoveryOutcome>();

  private operationSeq = 0;

  private latestToken = 0;

  private activeNodeId: string | null = null;

  private snapshotValue: PlanSnapshot | null = null;

  private outcomeValue: RecoveryOutcome | null = null;

  private errorValue: unknown = null;

  constructor(dependencies?: PlanRecoveryPresenterDependencies | RecoveryRpc | null);
  constructor(
    rpc: RecoveryRpc | null,
    snapshotSource?: SnapshotSource,
    plan?: PlanTarget,
  );
  constructor(
    depsOrRpc: PlanRecoveryPresenterDependencies | RecoveryRpc | null = null,
    positionalSource?: SnapshotSource,
    positionalPlan?: PlanTarget,
  ) {
    const deps = resolveDependencies(
      depsOrRpc,
      positionalSource,
      positionalPlan,
    );
    this.rpc = deps.rpc;
    this.snapshotSource = deps.snapshotSource;
    this.planTarget = deps.planTarget;
    this.projectId = deps.projectId;
    this.store = deps.store;
    this.defaultMaxAttempts = deps.maxAttempts;
    this.acceptPort = deps.acceptPort;
    this.supersedePort = deps.supersedePort;
    this.applyPort = deps.applyPort;

    if (
      this.rpc === null &&
      this.acceptPort === null &&
      this.supersedePort === null &&
      this.applyPort === null
    ) {
      throw new TypeError(
        "PlanRecoveryPresenter requires an RPC client or recovery ports",
      );
    }
  }

  /** True while at least one card waits for its command or snapshot. */
  get pending(): boolean {
    return this.pendingByNode.size > 0;
  }

  get pendingCount(): number {
    return this.pendingByNode.size;
  }

  /** The node of the most recently started gesture, or the last decision. */
  get activeNode(): string | null {
    return this.activeNodeId;
  }

  /** The last decision for the most recently started card, or null. */
  get lastOutcome(): RecoveryOutcome | null {
    return this.outcomeValue;
  }

  /** The last thrown or structured refusal, or null. */
  get lastError(): unknown {
    return this.errorValue;
  }

  /** True only when the newest card ended in a committed recovery. */
  get completed(): boolean {
    return this.outcomeValue?.completed === true;
  }

  /** The latest accepted/superseded plan snapshot, when one was read. */
  get snapshot(): PlanSnapshot | null {
    return this.currentSnapshot();
  }

  get lastSnapshot(): PlanSnapshot | null {
    return this.currentSnapshot();
  }

  /** Options for the active/last card. */
  get availableChoices(): readonly RecoveryOption[] {
    return this.availableOptions();
  }

  get options(): readonly RecoveryOption[] {
    return this.availableOptions();
  }

  get choices(): readonly RecoveryOption[] {
    return this.availableOptions();
  }

  isPending(nodeId?: string): boolean {
    return nodeId === undefined
      ? this.pending
      : this.pendingByNode.has(nodeId);
  }

  /**
   * Send the selected exit and re-read the plan snapshot on success.
   *
   * A command refusal is recorded as `status: "rejected"` and leaves the
   * current snapshot untouched. A response for an older gesture on the same
   * node is ignored before it can change the card or fetch a stale snapshot.
   */
  async recover(nodeId: string, choice: RecoveryChoice): Promise<void> {
    const safeNodeId = requiredId(nodeId, "nodeId");
    const normalized = bindChoiceToNode(
      normalizeRecoveryChoice(choice),
      safeNodeId,
    );
    const existing = this.pendingByNode.get(safeNodeId);
    if (existing !== undefined && existing.key === normalized.key) {
      await existing.promise;
      return;
    }

    const token = ++this.operationSeq;
    this.latestToken = token;
    this.currentByNode.set(safeNodeId, token);
    this.activeNodeId = safeNodeId;
    this.errorValue = null;

    const task = this.runRecovery(safeNodeId, normalized, token);
    const pending: PendingGesture = {
      token,
      key: normalized.key,
      promise: task,
    };
    this.pendingByNode.set(safeNodeId, pending);
    try {
      await task;
    } finally {
      if (this.pendingByNode.get(safeNodeId) === pending) {
        this.pendingByNode.delete(safeNodeId);
      }
    }
  }

  /**
   * Snippet-compatible entry point.
   *
   * `selectedOutcome` may be a complete choice or just `"accepted"` /
   * `"superseded"`; in the latter case `evidence` supplies the OID/report or
   * replacement id.
   */
  async applyRecovery(
    nodeId: string,
    selectedOutcome: RecoveryChoice | string,
    evidence?: unknown,
  ): Promise<void> {
    await this.recover(
      nodeId,
      mergeChoiceWithEvidence(selectedOutcome, evidence),
    );
  }

  /** Convenience form of the accepted exit. */
  async acceptCommit(
    nodeId: string,
    commitOid: string,
    reportRef: string,
  ): Promise<void> {
    await this.recover(nodeId, {
      outcome: "accepted",
      commitOid,
      reportRef,
    });
  }

  /** Convenience form of the superseded exit. */
  async supersede(
    nodeId: string,
    replacementNodeId: string,
    extras: {
      readonly replacementLevel?: number;
      readonly replacementPaths?: readonly string[];
      readonly replacementParentKey?: string | null;
    } = {},
  ): Promise<void> {
    await this.recover(nodeId, {
      outcome: "superseded",
      replacementNodeId,
      ...extras,
    });
  }

  /** Canonical status of one node in the latest snapshot. */
  statusOf(nodeId: string): string | null {
    const node = this.findNode(nodeId);
    if (node === null) {
      return null;
    }
    return canonicalStatus(firstText(node, ["status", "state"]));
  }

  nodeStatus(nodeId: string): string | null {
    return this.statusOf(nodeId);
  }

  /** The stored attempt counters of one node, if present. */
  attemptsOf(
    nodeId: string,
  ): { readonly used: number | null; readonly max: number | null } {
    const node = this.findNode(nodeId);
    return {
      used: node === null ? null : numberField(node, [
        "attempts_used",
        "attemptsUsed",
        "attempts",
      ]),
      max: node === null ? null : numberField(node, [
        "max_attempts",
        "maxAttempts",
        "attempt_limit",
        "attemptLimit",
      ]),
    };
  }

  /** The last decision recorded for one node, including a stale one. */
  outcomeFor(nodeId: string): RecoveryOutcome | null {
    return this.outcomesByNode.get(nodeId) ?? null;
  }

  completedFor(nodeId: string): boolean {
    return this.outcomesByNode.get(nodeId)?.completed === true;
  }

  /** The actions that the exhausted card offers. */
  availableOptions(
    node?: string | Readonly<Record<string, unknown>> | null,
  ): readonly RecoveryOption[] {
    return this.availability(node).options;
  }

  optionsFor(
    node?: string | Readonly<Record<string, unknown>> | null,
  ): readonly RecoveryOption[] {
    return this.availableOptions(node);
  }

  recoveryOptions(
    node?: string | Readonly<Record<string, unknown>> | null,
  ): readonly RecoveryOption[] {
    return this.availableOptions(node);
  }

  availability(
    node?: string | Readonly<Record<string, unknown>> | null,
  ): RecoveryAvailability {
    const requestedId =
      typeof node === "string"
        ? node
        : node === null || node === undefined
          ? this.activeNodeId ??
            this.outcomeValue?.nodeId ??
            this.currentSnapshot()
              ?.nodes.map((item) => nodeIdOf(asRecord(item)))
              .find((item): item is string => item !== null) ??
            ""
          : nodeIdOf(node) ?? "";
    const record =
      typeof node === "object" && node !== null
        ? node
        : requestedId.length === 0
          ? null
          : this.findNode(requestedId);
    if (record === null) {
      return availabilityOf(requestedId, null, this.defaultMaxAttempts);
    }
    return availabilityOf(requestedId, record, this.defaultMaxAttempts);
  }

  private async runRecovery(
    nodeId: string,
    choice: NormalizedRecoveryChoice,
    token: number,
  ): Promise<void> {
    let receipt: unknown;
    try {
      receipt = await this.send(choice);
    } catch (error) {
      if (!this.isCurrentForNode(nodeId, token)) {
        return;
      }
      const refused = refusedOutcome(
        nodeId,
        choice,
        error,
        this.currentSnapshot(),
      );
      this.outcomesByNode.set(nodeId, refused);
      if (token === this.latestToken) {
        this.outcomeValue = refused;
        this.errorValue = error;
      }
      return;
    }

    if (!this.isCurrentForNode(nodeId, token)) {
      return;
    }

    const isLatest = token === this.latestToken;
    let rawSnapshot: unknown = null;
    let snapshotError: unknown = null;
    if (isLatest || !this.hasPendingBesides(nodeId)) {
      try {
        rawSnapshot = await this.readSnapshot();
      } catch (error) {
        snapshotError = error;
      }
    }

    if (!this.isCurrentForNode(nodeId, token)) {
      return;
    }

    const snapshot =
      toPlanSnapshot(rawSnapshot) ?? toPlanSnapshot(receipt);
    if (snapshot !== null) {
      this.snapshotValue = snapshot;
      this.applyToStore(rawSnapshot);
      this.applyToView(snapshot, nodeId);
    }

    const committed: RecoveryOutcome = {
      status: choice.kind,
      kind: choice.kind,
      nodeId,
      method: choice.method,
      params: choice.params,
      receipt,
      snapshot: snapshot ?? this.currentSnapshot(),
      reason: snapshotError === null ? null : "snapshot-refresh-failed",
      message:
        snapshotError === null
          ? null
          : messageFrom(snapshotError, "Plan snapshot could not be refreshed"),
      error: snapshotError,
      completed: true,
    };
    this.outcomesByNode.set(nodeId, committed);
    if (isLatest) {
      this.outcomeValue = committed;
      this.errorValue = snapshotError;
    }
  }

  private async send(choice: NormalizedRecoveryChoice): Promise<unknown> {
    if (this.rpc !== null) {
      return await this.rpc.request(
        choice.method,
        choice.params as unknown as Readonly<Record<string, unknown>>,
      );
    }
    if (choice.kind === "accepted" && this.acceptPort !== null) {
      return await this.acceptPort(choice.params.node_id, choice.params);
    }
    if (choice.kind === "superseded" && this.supersedePort !== null) {
      return await this.supersedePort(choice.params.node_id, choice.params);
    }
    if (this.applyPort !== null) {
      return await this.applyPort(
        choice.params.node_id,
        choice.kind,
        choice.params,
      );
    }
    throw new TypeError(`No recovery port is configured for ${choice.method}`);
  }

  private async readSnapshot(): Promise<unknown> {
    if (this.snapshotSource !== null) {
      return await readSnapshotSource(this.snapshotSource, this.projectId);
    }
    const rpc = this.rpc;
    const projectId =
      this.projectId ?? projectIdOf(this.store);
    if (rpc !== null && projectId !== null) {
      return await rpc.request("app.snapshot", {
        project_id: projectId,
      });
    }
    const source = this.store;
    const get = methodOf(source, ["getSnapshot", "snapshot", "loadSnapshot"]);
    if (get !== null) {
      return await get(this.projectId);
    }
    return null;
  }

  private applyToStore(raw: unknown): void {
    if (raw === null || this.store === null) {
      return;
    }
    const root = asRecord(raw);
    if (root === null) {
      return;
    }
    const snapshot = asRecord(root["snapshot"]);
    if (snapshot === null || !Array.isArray(snapshot["sessions"])) {
      return;
    }
    const apply = methodOf(this.store, ["applySnapshot"]);
    if (apply !== null) {
      apply(raw);
    }
  }

  private applyToView(snapshot: PlanSnapshot, nodeId: string): void {
    const target = this.planTarget;
    if (target === null) {
      return;
    }
    const focus =
      typeof target === "object" && target !== null
        ? target.focusedId ?? nodeId
        : nodeId;
    if (typeof target === "function") {
      target(snapshot, focus);
      return;
    }
    if (typeof target.renderPlan === "function") {
      target.renderPlan(snapshot, focus);
      return;
    }
    if (typeof target.render === "function") {
      target.render(snapshot, focus);
      return;
    }
    if (typeof target.applySnapshot === "function") {
      target.applySnapshot(snapshot);
      return;
    }
    if (typeof target.update === "function") {
      target.update(snapshot);
      return;
    }
    if (typeof target.show === "function") {
      target.show(snapshot);
    }
  }

  private currentSnapshot(): PlanSnapshot | null {
    if (
      this.snapshotValue === null &&
      typeof this.planTarget === "object" &&
      this.planTarget !== null
    ) {
      const candidate = this.planTarget.snapshot;
      if (candidate !== undefined && candidate !== null) {
        this.snapshotValue = candidate;
      }
    }
    return this.snapshotValue;
  }

  private findNode(
    nodeId: string,
  ): Readonly<Record<string, unknown>> | null {
    const snapshot = this.currentSnapshot();
    if (snapshot === null) {
      return null;
    }
    for (const raw of snapshot.nodes) {
      const node = asRecord(raw);
      if (node === null) {
        continue;
      }
      if (
        nodeIdOf(node) === nodeId ||
        firstText(node, ["node_key", "nodeKey", "key"]) === nodeId
      ) {
        return node;
      }
    }
    return null;
  }

  private isCurrentForNode(nodeId: string, token: number): boolean {
    return this.currentByNode.get(nodeId) === token;
  }

  private hasPendingBesides(nodeId: string): boolean {
    for (const pendingNode of this.pendingByNode.keys()) {
      if (pendingNode !== nodeId) {
        return true;
      }
    }
    return false;
  }
}

/** Canonical alias used by callers that prefer the shorter name. */
export { PlanRecoveryPresenter as RecoveryPresenter };

/**
 * Normalize one choice into the exact RPC method and parameter object.
 *
 * The canonical contract uses camelCase; snake_case aliases are accepted so a
 * stored receipt can be replayed in tests without an adapter.
 */
export function normalizeRecoveryChoice(
  choice: RecoveryChoice | string,
  evidence?: unknown,
): NormalizedRecoveryChoice {
  const merged = mergeChoiceWithEvidence(choice, evidence);
  const rawRecord = asRecord(merged);
  if (rawRecord === null) {
    throw new TypeError("recovery choice must be an object or a known outcome");
  }
  const nestedEvidence = asRecord(rawRecord["evidence"]);
  const record: Readonly<Record<string, unknown>> =
    nestedEvidence === null
      ? rawRecord
      : { ...nestedEvidence, ...rawRecord };
  const kind = choiceKind(record);
  if (kind === "accepted") {
    const commitOid = validatedChoiceText(
      firstText(record, [
        "commitOid",
        "commit_oid",
        "acceptedCommitOid",
        "accepted_commit_oid",
        "oid",
        "commit",
      ]),
      "commitOid",
    );
    const reportRef = validatedChoiceText(
      firstText(record, [
        "reportRef",
        "report_ref",
        "acceptedReportRef",
        "accepted_report_ref",
        "report",
      ]),
      "reportRef",
    );
    const params: AcceptCommitParams = {
      node_id: "",
      commit_oid: commitOid,
      report_ref: reportRef,
    };
    return {
      kind,
      method: ACCEPT_COMMIT_METHOD,
      params,
      key: `${ACCEPT_COMMIT_METHOD}\u0000${commitOid}\u0000${reportRef}`,
    };
  }
  if (kind === "superseded") {
    const replacementNodeId = validatedChoiceText(
      firstText(record, [
        "replacementNodeId",
        "replacement_node_id",
        "replacementId",
        "replacement_id",
        "newNodeId",
        "new_node_id",
        "nodeId",
        "node_id",
        "id",
      ]),
      "replacementNodeId",
    );
    const level = numberField(record, [
      "replacementLevel",
      "replacement_level",
    ]);
    const paths = stringList(
      record["replacementPaths"] ?? record["replacement_paths"],
    );
    const parent =
      record["replacementParentKey"] ??
      record["replacement_parent_key"];
    const params: SupersedeParams = {
      node_id: "",
      replacement_node_id: replacementNodeId,
      ...(level === null ? {} : { replacement_level: level }),
      ...(paths.length === 0 ? {} : { replacement_paths: paths }),
      ...(parent === undefined
        ? {}
        : typeof parent === "string" || parent === null
          ? { replacement_parent_key: parent }
          : {}),
    };
    return {
      kind,
      method: SUPERSEDE_METHOD,
      params,
      key: `${SUPERSEDE_METHOD}\u0000${replacementNodeId}\u0000${level ?? ""}`,
    };
  }
  throw new TypeError(
    "recovery choice must be accepted or superseded",
  );
}

function bindChoiceToNode(
  choice: NormalizedRecoveryChoice,
  nodeId: string,
): NormalizedRecoveryChoice {
  if (choice.kind === "accepted") {
    return {
      ...choice,
      params: { ...choice.params, node_id: nodeId },
    };
  }
  return {
    ...choice,
    params: { ...choice.params, node_id: nodeId },
  };
}

function mergeChoiceWithEvidence(
  selected: RecoveryChoice | string,
  evidence: unknown,
): RecoveryChoice {
  if (typeof selected === "string") {
    return {
      ...(asRecord(evidence) ?? {}),
      outcome: selected,
    };
  }
  const record = asRecord(selected);
  if (record === null) {
    throw new TypeError("recovery choice must be an object or a string");
  }
  const extra = asRecord(evidence);
  return extra === null ? selected : { ...extra, ...record };
}

function choiceKind(
  record: Readonly<Record<string, unknown>>,
): RecoveryKind | null {
  for (const name of [
    "outcome",
    "kind",
    "type",
    "status",
    "action",
    "choice",
    "decision",
    "selectedOutcome",
  ]) {
    const raw = record[name];
    if (typeof raw !== "string") {
      continue;
    }
    const token = statusToken(raw);
    if (
      token === "accepted" ||
      token === "accept" ||
      token === "accept_commit" ||
      token === "manual_accepted" ||
      token === "commit" ||
      token === "done"
    ) {
      return "accepted";
    }
    if (
      token === "superseded" ||
      token === "supersede" ||
      token === "replace" ||
      token === "replaced" ||
      token === "replacement"
    ) {
      return "superseded";
    }
  }
  if (
    firstText(record, [
      "commitOid",
      "commit_oid",
      "acceptedCommitOid",
      "accepted_commit_oid",
    ]) !== null
  ) {
    return "accepted";
  }
  if (
    firstText(record, [
      "replacementNodeId",
      "replacement_node_id",
      "replacementId",
      "replacement_id",
    ]) !== null
  ) {
    return "superseded";
  }
  return null;
}

function availabilityOf(
  nodeId: string,
  node: Readonly<Record<string, unknown>> | null,
  defaultMaxAttempts: number | null,
): RecoveryAvailability {
  if (node === null) {
    return {
      nodeId,
      found: false,
      status: null,
      attemptsUsed: null,
      maxAttempts: defaultMaxAttempts ?? DEFAULT_MAX_ATTEMPTS,
      exhausted: false,
      canAccept: false,
      canSupersede: false,
      options: recoveryOptions(false, "node-not-found"),
    };
  }
  const status = canonicalStatus(firstText(node, ["status", "state"]));
  const attemptsUsed = numberField(node, [
    "attempts_used",
    "attemptsUsed",
    "attempts",
  ]);
  const maxAttempts =
    numberField(node, [
      "max_attempts",
      "maxAttempts",
      "attempt_limit",
      "attemptLimit",
    ]) ??
    defaultMaxAttempts ??
    DEFAULT_MAX_ATTEMPTS;
  const exhausted =
    attemptsUsed !== null && maxAttempts > 0
      ? attemptsUsed >= maxAttempts
      : status === "blocked" || status === "failed";
  const resolved = status !== null && RESOLVED_STATUSES.has(status);
  let reason: string | null = null;
  if (resolved) {
    reason = "already-resolved";
  } else if (!exhausted) {
    reason = "attempts-remaining";
  } else if (
    status !== null &&
    status !== "blocked" &&
    status !== "failed" &&
    status !== "pending"
  ) {
    reason = "status-not-recoverable";
  }
  const enabled = reason === null;
  return {
    nodeId,
    found: true,
    status,
    attemptsUsed,
    maxAttempts,
    exhausted,
    canAccept: enabled,
    canSupersede: enabled,
    options: recoveryOptions(enabled, reason),
  };
}

function recoveryOptions(
  enabled: boolean,
  reason: string | null,
): readonly RecoveryOption[] {
  return [
    {
      outcome: "accepted",
      kind: "accepted",
      label: "Manual accepted",
      enabled,
      available: enabled,
      disabled: !enabled,
      reason,
      requires: ["commitOid", "reportRef"],
      requiresCommitOid: true,
      requiresReportRef: true,
      requiresReplacementNodeId: false,
    },
    {
      outcome: "superseded",
      kind: "superseded",
      label: "Supersede with replacement",
      enabled,
      available: enabled,
      disabled: !enabled,
      reason,
      requires: ["replacementNodeId"],
      requiresCommitOid: false,
      requiresReportRef: false,
      requiresReplacementNodeId: true,
    },
  ];
}

function refusedOutcome(
  nodeId: string,
  choice: NormalizedRecoveryChoice,
  error: unknown,
  snapshot: PlanSnapshot | null,
): RecoveryOutcome {
  return {
    status: "rejected",
    kind: choice.kind,
    nodeId,
    method: choice.method,
    params: choice.params,
    receipt: null,
    snapshot,
    reason: reasonFrom(error) ?? "rejected",
    message: messageFrom(error, "Plan node recovery was refused"),
    error,
    completed: false,
  };
}

function resolveDependencies(
  depsOrRpc: PlanRecoveryPresenterDependencies | RecoveryRpc | null,
  positionalSource: SnapshotSource | undefined,
  positionalPlan: PlanTarget | undefined,
): ResolvedDependencies {
  let deps: PlanRecoveryPresenterDependencies = {};
  let rpc: RecoveryRpc | null = null;
  if (depsOrRpc !== null) {
    if (hasDependencyKeys(depsOrRpc)) {
      deps = depsOrRpc as PlanRecoveryPresenterDependencies;
      rpc =
        firstRpc(deps) ??
        (hasRequest(depsOrRpc) ? (depsOrRpc as RecoveryRpc) : null);
    } else if (hasRequest(depsOrRpc)) {
      rpc = depsOrRpc as RecoveryRpc;
    } else {
      deps = depsOrRpc as PlanRecoveryPresenterDependencies;
    }
  }

  let snapshotSource = firstSnapshotSource(deps);
  let planTarget = firstPlanTarget(deps);
  const positionals: Array<SnapshotSource | PlanTarget | undefined> = [
    positionalSource,
    positionalPlan,
  ];
  for (const positional of positionals) {
    if (positional === undefined) {
      continue;
    }
    if (isPlanTarget(positional)) {
      planTarget = positional as PlanTarget;
    } else if (isSnapshotSource(positional)) {
      snapshotSource = positional as SnapshotSource;
    }
  }

  const applyMethod = methodOf(planTarget, ["applyRecovery"]);
  return {
    rpc,
    snapshotSource,
    planTarget,
    projectId:
      firstTextRecord(deps, ["projectId", "project_id"]) ?? null,
    store: deps.store ?? null,
    maxAttempts: numberField(deps, ["maxAttempts", "max_attempts"]),
    acceptPort: portOf(deps.acceptCommit),
    supersedePort: portOf(deps.supersede),
    applyPort:
      typeof deps.applyRecovery === "function"
        ? deps.applyRecovery
        : applyMethod === null
          ? null
          : (applyMethod as RecoveryApplyPort),
  };
}

function hasDependencyKeys(
  value: PlanRecoveryPresenterDependencies | RecoveryRpc,
): boolean {
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  return [
    "rpc",
    "client",
    "transport",
    "ws",
    "snapshots",
    "snapshot",
    "snapshotSource",
    "loadSnapshot",
    "reload",
    "fetchSnapshot",
    "plan",
    "view",
    "planView",
    "target",
    "renderPlan",
    "projectId",
    "project_id",
    "store",
    "maxAttempts",
    "max_attempts",
    "acceptCommit",
    "supersede",
    "applyRecovery",
  ].some((name) => name in record);
}

function firstRpc(
  deps: PlanRecoveryPresenterDependencies,
): RecoveryRpc | null {
  for (const value of [deps.rpc, deps.client, deps.transport, deps.ws]) {
    if (hasRequest(value)) {
      return value as RecoveryRpc;
    }
  }
  return null;
}

function firstSnapshotSource(
  deps: PlanRecoveryPresenterDependencies,
): SnapshotSource {
  for (const value of [
    deps.snapshots,
    deps.snapshot,
    deps.snapshotSource,
    deps.loadSnapshot,
    deps.reload,
    deps.fetchSnapshot,
  ]) {
    if (value !== undefined && value !== null) {
      return value;
    }
  }
  return null;
}

function firstPlanTarget(
  deps: PlanRecoveryPresenterDependencies,
): PlanTarget {
  for (const value of [
    deps.plan,
    deps.view,
    deps.planView,
    deps.target,
    deps.renderPlan,
  ]) {
    if (value !== undefined && value !== null) {
      return value;
    }
  }
  return null;
}

function isPlanTarget(value: SnapshotSource | PlanTarget): boolean {
  if (typeof value === "function") {
    return value.length >= 2;
  }
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  return [
    "renderPlan",
    "render",
    "applySnapshot",
    "update",
    "show",
    "select",
  ].some((name) => typeof record[name] === "function");
}

function isSnapshotSource(value: SnapshotSource | PlanTarget): boolean {
  if (typeof value === "function") {
    return true;
  }
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  if (Array.isArray(record["nodes"])) {
    return true;
  }
  return [
    "get",
    "load",
    "read",
    "refresh",
    "takeSnapshot",
    "fetch",
    "query",
  ].some((name) => typeof record[name] === "function");
}

function hasRequest(value: unknown): value is RecoveryRpc {
  return methodOf(value, ["request"]) !== null;
}

function portOf(value: unknown): RecoveryPort | null {
  return typeof value === "function" ? (value as RecoveryPort) : null;
}

async function readSnapshotSource(
  source: SnapshotSource,
  projectId: string | null,
): Promise<unknown> {
  if (source === null) {
    return null;
  }
  if (typeof source === "function") {
    return await source(projectId);
  }
  const method = methodOf(source, [
    "get",
    "load",
    "read",
    "refresh",
    "takeSnapshot",
    "fetch",
    "query",
    "snapshot",
  ]);
  if (method !== null) {
    return await method(projectId);
  }
  return source;
}

function projectIdOf(value: unknown): string | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const raw =
    record["activeProjectId"] ?? record["active_project_id"];
  return typeof raw === "string" && raw.length > 0 ? raw : null;
}

function methodOf(
  value: unknown,
  names: readonly string[],
): ((...args: readonly unknown[]) => unknown) | null {
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  for (const name of names) {
    const field = record[name];
    if (typeof field === "function") {
      return (field as (...args: readonly unknown[]) => unknown).bind(value);
    }
  }
  return null;
}

function toPlanSnapshot(value: unknown): PlanSnapshot | null {
  let root = asRecord(value);
  for (let depth = 0; root !== null && depth < 3; depth += 1) {
    const nested = asRecord(root["result"]);
    if (nested === null || Array.isArray(root["nodes"])) {
      break;
    }
    root = nested;
  }
  if (root === null) {
    return null;
  }
  const candidates: Array<Readonly<Record<string, unknown>>> = [];
  for (const name of [
    "plan",
    "snapshot",
    "state",
    "data",
    "planSnapshot",
    "plan_snapshot",
  ]) {
    const candidate = asRecord(root[name]);
    if (candidate !== null) {
      candidates.push(candidate);
    }
  }
  candidates.push(root);
  for (const candidate of candidates) {
    if (!Array.isArray(candidate["nodes"])) {
      continue;
    }
    const plan: Record<string, unknown> = {};
    for (const name of [
      "plan_id",
      "planId",
      "id",
      "title",
      "name",
      "phase",
      "topology",
      "revision",
    ]) {
      if (candidate[name] !== undefined) {
        plan[name] = candidate[name];
      } else if (root[name] !== undefined) {
        plan[name] = root[name];
      }
    }
    plan["nodes"] = candidate["nodes"];
    const edges =
      candidate["edges"] ?? root["edges"];
    if (Array.isArray(edges)) {
      plan["edges"] = edges;
    }
    return plan as unknown as PlanSnapshot;
  }
  return null;
}

function nodeIdOf(
  node: Readonly<Record<string, unknown>> | null,
): string | null {
  if (node === null) {
    return null;
  }
  return firstText(node, [
    "node_id",
    "nodeId",
    "id",
    "node_key",
    "nodeKey",
    "key",
  ]);
}

function canonicalStatus(value: string | null): string | null {
  if (value === null) {
    return null;
  }
  const token = statusToken(value);
  switch (token) {
    case "complete":
    case "completed":
    case "success":
    case "succeeded":
      return "done";
    case "canceled":
      return "cancelled";
    case "manual_accepted":
    case "manually_accepted":
    case "accept":
      return "accepted";
    case "replace":
    case "replaced":
    case "replacement":
    case "supersede":
      return "superseded";
    default:
      return token.length === 0 ? null : token;
  }
}

function statusToken(value: string): string {
  return value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_");
}

function validatedChoiceText(
  value: string | null,
  field: string,
): string {
  return requiredId(value ?? "", field);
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

function reasonFrom(value: unknown): string | null {
  const root = asRecord(value);
  if (root === null) {
    return null;
  }
  const data = asRecord(root["data"]);
  const details =
    asRecord(data?.["details"]) ?? asRecord(root["details"]);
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

function firstTextRecord(
  value: Readonly<Record<string, unknown>>,
  names: readonly string[],
): string | null {
  return firstText(value, names);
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

function numberField(
  value: Readonly<Record<string, unknown>> | null,
  names: readonly string[],
): number | null {
  if (value === null) {
    return null;
  }
  for (const name of names) {
    const field = value[name];
    if (Array.isArray(field)) {
      return field.length;
    }
    if (typeof field === "number" && Number.isFinite(field)) {
      return Math.trunc(field);
    }
    if (typeof field === "string" && /^\d+$/.test(field.trim())) {
      return Number.parseInt(field, 10);
    }
  }
  return null;
}

function stringList(value: unknown): readonly string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(
    (item): item is string => typeof item === "string" && item.length > 0,
  );
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}
