/**
 * Concept view: show one confirmed concept revision and its sources.
 *
 * A concept is addressed by ``(projectId, slug, revision)``. The rendered
 * section carries that key in its data attributes, so opening revision 1 and
 * revision 2 of the same slug yields two distinguishable images. The current
 * revision, its immutable body, and the source labels/URLs come from the
 * confirmed result (K05) and never from a pending research job (K06).
 *
 * Asynchronous research is rendered in a separate ``concept-research``
 * section. A queued, running, failed, or action-required job updates only that
 * section: the saved revision, body, and source links stay on screen.
 *
 * Markdown is rendered by a small DOM-only renderer. It never assigns raw
 * HTML: headings, lists, code, emphasis, and links are created as elements,
 * every text run is set through ``textContent``, and a link is emitted only
 * for a safe scheme. Source links use the DTO label and URL verbatim. The
 * whole operation is O(B) in the body bytes with O(B) retained DOM.
 */

export interface ConceptSourceView {
  readonly url?: string;
  readonly href?: string;
  readonly link?: string;
  readonly title?: string;
  readonly label?: string;
  readonly name?: string;
}

export type ConceptSourceLike =
  | ConceptSourceView
  | string
  | readonly [string, string?];

export interface ConceptRevisionBodyView {
  readonly revision_id?: string;
  readonly revisionId?: string;
  readonly revision_num?: number | string;
  readonly revisionNum?: number | string;
  readonly revision?: number | string | ConceptRevisionBodyView | null;
  readonly currentRevision?: number | string | null;
  readonly current_revision?: number | string | null;
  readonly projectId?: string;
  readonly project_id?: string;
  readonly slug?: string;
  readonly conceptSlug?: string;
  readonly concept_slug?: string;
  readonly title?: string;
  readonly summary?: string;
  readonly body?: string;
  readonly markdown_content?: string;
  readonly markdownContent?: string;
  readonly markdown?: string;
  readonly content?: string;
  readonly text?: string;
  readonly status?: string;
  readonly sources?: readonly ConceptSourceLike[] | null;
  readonly created_at_epoch_ms?: number;
  readonly createdAtEpochMs?: number;
  readonly [key: string]: unknown;
}

export interface ResearchErrorView {
  readonly code?: string;
  readonly message?: string;
  readonly retryable?: boolean;
  readonly [key: string]: unknown;
}

export interface ResearchStateView {
  readonly job_id?: string;
  readonly jobId?: string;
  readonly state?: string;
  readonly status?: string;
  readonly progress_pct?: number;
  readonly progressPct?: number;
  readonly stage_label?: string;
  readonly stageLabel?: string;
  readonly stage?: string;
  readonly outcome?: unknown;
  readonly error?: ResearchErrorView | string | null;
  readonly reason_code?: string;
  readonly reasonCode?: string;
  readonly message?: string;
  readonly action_required?: boolean;
  readonly actionRequired?: boolean;
  readonly terminal?: boolean;
  readonly [key: string]: unknown;
}

export interface ConceptRevisionView {
  readonly projectId?: string;
  readonly project_id?: string;
  readonly slug?: string;
  readonly conceptSlug?: string;
  readonly concept_slug?: string;
  readonly currentRevision?:
    | number
    | string
    | ConceptRevisionBodyView
    | null;
  readonly current_revision?:
    | number
    | string
    | ConceptRevisionBodyView
    | null;
  readonly revision?:
    | number
    | string
    | ConceptRevisionBodyView
    | null;
  readonly revision_num?: number | string;
  readonly revisionNum?: number | string;
  readonly revision_id?: string;
  readonly revisionId?: string;
  readonly title?: string;
  readonly summary?: string;
  readonly body?: string;
  readonly markdown_content?: string;
  readonly markdownContent?: string;
  readonly markdown?: string;
  readonly content?: string;
  readonly text?: string;
  readonly status?: string;
  readonly sources?: readonly ConceptSourceLike[] | null;
  readonly revisions?: readonly ConceptRevisionBodyView[];
  readonly history?: readonly ConceptRevisionBodyView[];
  readonly research?: ResearchStateView | string | null;
  readonly researchJob?: ResearchStateView | string | null;
  readonly job?: ResearchStateView | string | null;
  readonly [key: string]: unknown;
}

/** The public source shape after normalization. */
export interface ConceptSourceRef {
  readonly url: string;
  readonly title: string;
  readonly label: string;
}

interface NormalizedRevision {
  readonly projectId: string;
  readonly slug: string;
  readonly revision: number;
  readonly revisionId: string | null;
  readonly title: string;
  readonly summary: string;
  readonly body: string;
  readonly status: string;
  readonly sources: readonly ConceptSourceRef[];
  readonly createdAtEpochMs: number | null;
}

interface IndexedRevision {
  readonly normalized: NormalizedRevision;
  readonly order: number;
}

interface NormalizedResearch {
  readonly jobId: string | null;
  readonly state: string;
  readonly status: string;
  readonly phase: string;
  readonly progressPct: number | null;
  readonly stage: string | null;
  readonly reasonCode: string | null;
  readonly message: string | null;
  readonly errorCode: string | null;
  readonly errorMessage: string | null;
  readonly retryable: boolean | null;
  readonly actionRequired: boolean;
}

type RawRecord = Readonly<Record<string, unknown>>;

const PROJECT_FIELDS = ["projectId", "project_id"] as const;
const SLUG_FIELDS = [
  "slug",
  "conceptSlug",
  "concept_slug",
  "concept",
  "name",
] as const;
const REVISION_FIELDS = [
  "revision_num",
  "revisionNum",
  "revision_number",
  "revisionNumber",
] as const;
const REVISION_ID_FIELDS = ["revision_id", "revisionId", "id"] as const;
const BODY_FIELDS = [
  "body",
  "markdown_content",
  "markdownContent",
  "markdown",
  "content",
  "text",
] as const;
const TITLE_FIELDS = ["title", "name"] as const;
const SUMMARY_FIELDS = ["summary", "description"] as const;
const STATUS_FIELDS = ["status", "state"] as const;
const SOURCE_FIELDS = ["sources", "source_refs", "sourceRefs"] as const;
const HISTORY_FIELDS = ["revisions", "history"] as const;

const RESEARCH_FIELDS = ["research", "researchJob", "job"] as const;
const RESEARCH_STATE_FIELDS = [
  "state",
  "phase",
  "research_state",
  "researchState",
] as const;
const RESEARCH_STATUS_FIELDS = ["status", "job_status", "jobStatus"] as const;
const RESEARCH_PROGRESS_FIELDS = [
  "progress_pct",
  "progressPct",
  "progress",
] as const;
const RESEARCH_STAGE_FIELDS = [
  "stage_label",
  "stageLabel",
  "stage",
  "stage_name",
  "stageName",
] as const;
const RESEARCH_MESSAGE_FIELDS = ["message", "summary", "safe_message"] as const;
const RESEARCH_REASON_FIELDS = [
  "reason_code",
  "reasonCode",
  "reason",
  "code",
] as const;

/**
 * Render one confirmed concept into an explicit root, or into
 * ``#concept``/``[data-concept]``.
 *
 * This is the contract entry point required by W12. The body and every source
 * are rendered safely; the revision number is part of the DOM key.
 */
export function showConcept(
  concept: ConceptRevisionView,
  root?: HTMLElement | null,
): void {
  sharedView(root).showConcept(concept);
}

/**
 * Render a revision value plus source labels.
 *
 * The snippet form ``renderRevision(concept.currentRevision, concept.sources)``
 * is accepted as well as a complete ``ConceptRevisionView``. A bare revision
 * number is rendered as one revision with the supplied sources.
 */
export function renderRevision(
  revision: ConceptRevisionView | ConceptRevisionBodyView | number | string,
  sources?: readonly ConceptSourceLike[] | null,
  root?: HTMLElement | null,
): void {
  const target = requireRoot(root ?? defaultConceptRoot());
  const view = sharedView(target);
  if (isRevisionNumber(revision)) {
    view.showConcept({
      slug: "concept",
      currentRevision: revision,
      sources: sources ?? [],
    });
    return;
  }
  if (isConceptView(revision)) {
    view.showConcept({
      ...revision,
      sources: sources ?? revision.sources ?? [],
    });
    return;
  }
  const body = revision as ConceptRevisionBodyView;
  view.showConcept({
    projectId: firstText(body, PROJECT_FIELDS) ?? "",
    slug: firstText(body, SLUG_FIELDS) ?? "concept",
    currentRevision: body,
    sources: sources ?? sourceArray(body) ?? [],
  });
}

/** Index a set of concepts and open the newest revision with this slug. */
export function openConcept(
  slug: string,
  concepts: readonly ConceptRevisionView[],
  root?: HTMLElement | null,
  revision?: number | null,
  projectId?: string | null,
): boolean {
  const view = sharedView(root);
  view.load(concepts);
  return view.open(slug, revision ?? null, projectId ?? null);
}

/**
 * Interactive Concept panel bound to its root element.
 *
 * ``load`` indexes every supplied concept and its revision history.
 * ``open`` selects one revision by slug (optionally by project and revision
 * number). ``showConcept`` renders one exact confirmed result. Research jobs
 * are applied through ``showResearch`` and never mutate the saved revision.
 */
export class ConceptView {
  private readonly root: HTMLElement;

  private readonly indexed = new Map<string, IndexedRevision>();

  private readonly latest = new Map<string, IndexedRevision>();

  private currentValue: NormalizedRevision | null = null;

  private researchValue: NormalizedResearch | null = null;

  private refusalValue: string | null = null;

  private orderValue = 0;

  constructor(root: HTMLElement) {
    this.root = requireRoot(root);
  }

  get currentRevision(): number | null {
    return this.currentValue?.revision ?? null;
  }

  get revision(): number | null {
    return this.currentRevision;
  }

  get slug(): string | null {
    return this.currentValue?.slug ?? null;
  }

  get projectId(): string | null {
    return this.currentValue?.projectId ?? null;
  }

  get body(): string | null {
    return this.currentValue?.body ?? null;
  }

  get sources(): readonly ConceptSourceRef[] {
    return this.currentValue?.sources ?? [];
  }

  get research(): NormalizedResearch | null {
    return this.researchValue;
  }

  get researchState(): string | null {
    return this.researchValue?.phase ?? null;
  }

  get lastRefusal(): string | null {
    return this.refusalValue;
  }

  /** DOM key of the current image: project, slug, and immutable revision. */
  get domKey(): string | null {
    return this.currentValue === null
      ? null
      : conceptKey(this.currentValue);
  }

  /** Replace the index with the supplied concepts and their histories. */
  load(concepts: readonly ConceptRevisionView[]): void {
    this.indexed.clear();
    this.latest.clear();
    this.orderValue = 0;
    for (const concept of concepts) {
      this.add(concept);
    }
  }

  /** Alias used by presenters that publish a complete revision list. */
  setConcepts(concepts: readonly ConceptRevisionView[]): void {
    this.load(concepts);
  }

  /** Alias for a caller that keeps the concept history in one array. */
  setRevisions(concepts: readonly ConceptRevisionView[]): void {
    this.load(concepts);
  }

  /** Add one concept and every revision in its history to the index. */
  add(concept: ConceptRevisionView): void {
    const record = asRecord(concept);
    if (record === null) {
      throw new TypeError("Concept revision must be an object");
    }
    const current = normalizeConcept(concept);
    for (const historical of revisionRecords(record)) {
      const candidate: ConceptRevisionView = {
        projectId: firstText(historical, PROJECT_FIELDS) ?? current.projectId,
        slug: firstText(historical, SLUG_FIELDS) ?? current.slug,
        currentRevision: historical,
        sources: sourceArray(historical) ?? [],
      };
      this.addNormalized(normalizeConcept(candidate));
    }
    this.addNormalized(current);
  }

  /** Add one exact revision record under a known project and slug. */
  addRevision(
    projectId: string,
    slug: string,
    revision: ConceptRevisionBodyView,
  ): void {
    const normalized = normalizeConcept({
      projectId,
      slug,
      currentRevision: revision,
      sources: sourceArray(revision) ?? [],
    });
    this.addNormalized(normalized);
  }

  /**
   * Open one confirmed revision by slug.
   *
   * Without ``revision`` the highest indexed revision wins. With ``revision``
   * only that exact immutable revision is rendered. A missing match returns
   * false and leaves the previous image untouched.
   */
  open(
    slug: string,
    revision?: number | null,
    projectId?: string | null,
  ): boolean {
    if (typeof slug !== "string" || slug.length === 0) {
      this.refusalValue = "invalid-slug";
      return false;
    }
    let chosen: IndexedRevision | null = null;
    for (const entry of this.indexed.values()) {
      const normalized = entry.normalized;
      if (normalized.slug !== slug) {
        continue;
      }
      if (
        projectId !== undefined &&
        projectId !== null &&
        normalized.projectId !== projectId
      ) {
        continue;
      }
      if (revision !== undefined && revision !== null) {
        if (normalized.revision !== revision) {
          continue;
        }
      }
      if (chosen === null || compareRevisions(entry, chosen) > 0) {
        chosen = entry;
      }
    }
    if (chosen === null) {
      this.refusalValue = "not-found";
      return false;
    }
    this.currentValue = chosen.normalized;
    this.researchValue = null;
    this.refusalValue = null;
    renderConcept(this.root, chosen.normalized, null);
    return true;
  }

  /** Alias used by callers that name the action ``openBySlug``. */
  openBySlug(
    slug: string,
    revision?: number | null,
    projectId?: string | null,
  ): boolean {
    return this.open(slug, revision, projectId);
  }

  /** Alias for the same selection operation. */
  showBySlug(
    slug: string,
    revision?: number | null,
    projectId?: string | null,
  ): boolean {
    return this.open(slug, revision, projectId);
  }

  /** Select an indexed revision by slug without throwing on a miss. */
  select(
    slug: string,
    revision?: number | null,
    projectId?: string | null,
  ): boolean {
    return this.open(slug, revision, projectId);
  }

  /** Render one exact confirmed concept revision. */
  showConcept(concept: ConceptRevisionView): void {
    const normalized = normalizeConcept(concept);
    this.add(concept);
    this.currentValue = normalized;
    this.researchValue = normalizeResearch(
      firstRecord(concept, RESEARCH_FIELDS),
    );
    this.refusalValue = null;
    renderConcept(this.root, normalized, this.researchValue);
  }

  /**
   * Apply the separate async research state.
   *
   * Only the research section is replaced; the confirmed revision, body, and
   * source links remain those of the last accepted concept. ``null`` returns
   * the section to the idle state.
   */
  showResearch(research: ResearchStateView | string | null): void {
    this.researchValue = normalizeResearch(research);
    if (this.currentValue === null) {
      renderResearchOnly(this.root, this.researchValue);
      return;
    }
    renderConcept(this.root, this.currentValue, this.researchValue);
  }

  /** Alias for presenters that publish a poll result. */
  applyResearch(research: ResearchStateView | string | null): void {
    this.showResearch(research);
  }

  /** Remove the image and forget the indexed revisions. */
  clear(): void {
    this.indexed.clear();
    this.latest.clear();
    this.currentValue = null;
    this.researchValue = null;
    this.refusalValue = null;
    this.root.replaceChildren();
  }

  private addNormalized(normalized: NormalizedRevision): void {
    this.orderValue += 1;
    const entry: IndexedRevision = {
      normalized,
      order: this.orderValue,
    };
    this.indexed.set(revisionKey(normalized), entry);
    const latestKey = scopeKey(normalized.projectId, normalized.slug);
    const previous = this.latest.get(latestKey);
    if (previous === null || previous === undefined) {
      this.latest.set(latestKey, entry);
      return;
    }
    if (compareRevisions(entry, previous) >= 0) {
      this.latest.set(latestKey, entry);
    }
  }
}

const sharedViews = new WeakMap<HTMLElement, ConceptView>();

function sharedView(root?: HTMLElement | null): ConceptView {
  const target = requireRoot(root ?? defaultConceptRoot());
  let view = sharedViews.get(target);
  if (view === undefined) {
    view = new ConceptView(target);
    sharedViews.set(target, view);
  }
  return view;
}

function renderConcept(
  root: HTMLElement,
  concept: NormalizedRevision,
  research: NormalizedResearch | null,
): void {
  const target = requireRoot(root);
  const owner = target.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Concept root must belong to a document");
  }

  const key = conceptKey(concept);
  setData(target, "view", "concept");
  setData(target, "projectId", concept.projectId);
  setData(target, "slug", concept.slug);
  setData(target, "revision", String(concept.revision));
  setData(target, "conceptKey", key);
  setData(target, "key", key);

  const section = element(owner, "section", "concept-view");
  section.tabIndex = 0;
  setData(section, "projectId", concept.projectId);
  setData(section, "slug", concept.slug);
  setData(section, "revision", String(concept.revision));
  setData(section, "conceptKey", key);
  setData(section, "key", key);
  setData(section, "status", concept.status);

  section.append(
    headerNode(owner, concept),
    bodyNode(owner, concept),
    sourcesNode(owner, concept),
  );
  if (research !== null) {
    section.append(researchNode(owner, research));
  } else {
    section.append(idleResearchNode(owner));
  }

  target.replaceChildren(section);
}

function headerNode(owner: Document, concept: NormalizedRevision): HTMLElement {
  const header = element(owner, "header", "concept-header");
  setData(header, "slug", concept.slug);
  setData(header, "revision", String(concept.revision));

  const title = element(owner, "h2", "concept-title");
  title.textContent = concept.title;
  setData(title, "slug", concept.slug);

  const slug = element(owner, "code", "concept-slug");
  slug.textContent = concept.slug;
  setData(slug, "slug", concept.slug);

  const revision = element(owner, "span", "concept-revision");
  revision.textContent = `Revision ${concept.revision}`;
  setData(revision, "revision", String(concept.revision));

  const revisionNumber = element(
    owner,
    "span",
    "concept-revision-number concept-current-revision",
  );
  revisionNumber.textContent = String(concept.revision);
  setData(revisionNumber, "revision", String(concept.revision));

  header.append(title, slug, revision, revisionNumber);

  if (concept.revisionId !== null) {
    const id = element(owner, "code", "concept-revision-id");
    id.textContent = concept.revisionId;
    setData(id, "revisionId", concept.revisionId);
    header.append(id);
  }
  if (concept.status.length > 0) {
    const status = element(owner, "span", `concept-status concept-status-${token(concept.status)}`);
    status.textContent = concept.status;
    setData(status, "status", concept.status);
    header.append(status);
  }
  return header;
}

function bodyNode(owner: Document, concept: NormalizedRevision): HTMLElement {
  const body = element(owner, "div", "concept-body concept-markdown");
  setData(body, "slug", concept.slug);
  setData(body, "revision", String(concept.revision));
  renderMarkdownInto(owner, body, concept.body);
  if (concept.body.length === 0) {
    const empty = element(owner, "p", "concept-body-empty");
    empty.textContent = "This revision has no body";
    body.append(empty);
  }
  return body;
}

function sourcesNode(
  owner: Document,
  concept: NormalizedRevision,
): HTMLElement {
  const section = element(owner, "section", "concept-sources");
  setData(section, "count", String(concept.sources.length));
  setData(section, "slug", concept.slug);
  setData(section, "revision", String(concept.revision));

  const heading = element(owner, "h3", "concept-sources-title");
  heading.textContent = `Sources ${concept.sources.length}`;
  section.append(heading);

  if (concept.sources.length === 0) {
    const empty = element(owner, "p", "concept-sources-empty");
    empty.textContent = "No sources in this revision";
    section.append(empty);
    return section;
  }

  const list = element(owner, "ul", "concept-source-list");
  concept.sources.forEach((source, index) => {
    const item = element(owner, "li", "concept-source");
    setData(item, "url", source.url);
    setData(item, "label", source.label);
    setData(item, "index", String(index));
    if (source.title.length > 0) {
      setData(item, "title", source.title);
    }

    if (isSafeHref(source.url)) {
      const link = anchorNode(
        owner,
        "concept-source-link",
        source.url,
        source.label,
      );
      setData(link, "url", source.url);
      setData(link, "label", source.label);
      setData(link, "index", String(index));
      item.append(link);
    } else {
      const label = element(owner, "span", "concept-source-link");
      label.textContent = source.label;
      setData(label, "url", source.url);
      setData(label, "label", source.label);
      setData(label, "index", String(index));
      setData(label, "unsafe", "true");
      item.append(label);
    }

    if (source.title.length > 0 && source.title !== source.url) {
      const url = element(owner, "code", "concept-source-url");
      url.textContent = source.url;
      setData(url, "url", source.url);
      item.append(url);
    }
    list.append(item);
  });
  section.append(list);
  return section;
}

function researchNode(
  owner: Document,
  research: NormalizedResearch,
): HTMLElement {
  const section = element(
    owner,
    "section",
    `concept-research concept-research-${research.phase}`,
  );
  setData(section, "state", research.phase);
  setData(section, "rawState", research.state);
  setData(section, "status", research.status);
  if (research.jobId !== null) {
    setData(section, "jobId", research.jobId);
  }

  const heading = element(owner, "h3", "concept-research-title");
  heading.textContent = "Research";
  section.append(heading);

  const state = element(owner, "p", "concept-research-state");
  state.textContent = researchLabel(research);
  setData(state, "state", research.phase);
  setData(state, "status", research.status);
  section.append(state);

  if (research.progressPct !== null) {
    const progress = element(owner, "p", "concept-research-progress");
    progress.textContent = `Progress: ${research.progressPct}%`;
    setData(progress, "progress", String(research.progressPct));
    section.append(progress);
  }
  if (research.stage !== null) {
    const stage = element(owner, "p", "concept-research-stage");
    stage.textContent = `Stage: ${research.stage}`;
    setData(stage, "stage", research.stage);
    section.append(stage);
  }
  if (research.reasonCode !== null) {
    const reason = element(owner, "p", "concept-research-reason");
    reason.textContent = `Reason: ${research.reasonCode}`;
    setData(reason, "reason", research.reasonCode);
    section.append(reason);
  }
  if (research.message !== null) {
    const message = element(owner, "p", "concept-research-message");
    message.textContent = research.message;
    section.append(message);
  }
  if (research.errorCode !== null || research.errorMessage !== null) {
    const error = element(owner, "p", "concept-research-error");
    const code = research.errorCode === null ? "error" : research.errorCode;
    error.textContent =
      research.errorMessage === null
        ? `Error: ${code}`
        : `Error (${code}): ${research.errorMessage}`;
    if (research.errorCode !== null) {
      setData(error, "code", research.errorCode);
    }
    if (research.errorMessage !== null) {
      setData(error, "message", research.errorMessage);
    }
    section.append(error);
  }
  return section;
}

function idleResearchNode(owner: Document): HTMLElement {
  const section = element(owner, "section", "concept-research concept-research-idle");
  setData(section, "state", "idle");
  const heading = element(owner, "h3", "concept-research-title");
  heading.textContent = "Research";
  const state = element(owner, "p", "concept-research-state");
  state.textContent = "No research job";
  setData(state, "state", "idle");
  section.append(heading, state);
  return section;
}

function renderResearchOnly(
  root: HTMLElement,
  research: NormalizedResearch | null,
): void {
  const owner = root.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Concept root must belong to a document");
  }
  root.replaceChildren(
    research === null
      ? idleResearchNode(owner)
      : researchNode(owner, research),
  );
}

/** Render a safe markdown fragment into an existing element. */
export function renderSafeMarkdown(
  markdown: string,
  root: HTMLElement,
): void {
  const target = requireRoot(root);
  const owner = target.ownerDocument;
  if (owner === null || owner === undefined) {
    throw new TypeError("Markdown root must belong to a document");
  }
  target.replaceChildren();
  renderMarkdownInto(owner, target, markdown);
}

function renderMarkdownInto(
  owner: Document,
  root: HTMLElement,
  markdown: string,
): void {
  const lines = markdown.replaceAll("\r\n", "\n").replaceAll("\r", "\n").split("\n");
  let index = 0;
  while (index < lines.length) {
    const line = lines[index] ?? "";
    if (line.trim().length === 0) {
      index += 1;
      continue;
    }

    const fence = /^\s*```/.exec(line);
    if (fence !== null) {
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index] ?? "")) {
        code.push(lines[index] ?? "");
        index += 1;
      }
      if (index < lines.length) {
        index += 1;
      }
      const pre = element(owner, "pre", "md-code-block");
      const block = element(owner, "code", "md-code");
      block.textContent = code.join("\n");
      pre.append(block);
      root.append(pre);
      continue;
    }

    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (heading !== null) {
      const level = String(heading[1]?.length ?? 1);
      const node = element(owner, `h${level}`, `md-heading md-heading-${level}`);
      appendInline(owner, node, heading[2] ?? "");
      root.append(node);
      index += 1;
      continue;
    }

    if (isRule(line)) {
      root.append(element(owner, "hr", "md-rule"));
      index += 1;
      continue;
    }

    if (line.trim().startsWith("|") && TABLE_RULE.test(lines[index + 1] ?? "")) {
      const table = element(owner, "table", "md-table");
      for (let head = true; (lines[index] ?? "").trim().startsWith("|"); head = false) {
        const row = element(owner, "tr", "md-table-row");
        for (const cell of tableCells(lines[index] ?? "")) {
          const node = element(owner, head ? "th" : "td", "md-table-cell");
          appendInline(owner, node, cell);
          row.append(node);
        }
        table.append(row);
        index += head ? 2 : 1;
      }
      root.append(table);
      continue;
    }

    const unordered = /^\s*[-*+]\s+(.*)$/.exec(line);
    if (unordered !== null) {
      const list = element(owner, "ul", "md-list md-list-unordered");
      while (index < lines.length) {
        const item = /^\s*[-*+]\s+(.*)$/.exec(lines[index] ?? "");
        if (item === null) {
          break;
        }
        const entry = element(owner, "li", "md-list-item");
        appendInline(owner, entry, item[1] ?? "");
        list.append(entry);
        index += 1;
      }
      root.append(list);
      continue;
    }

    const ordered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (ordered !== null) {
      const list = element(owner, "ol", "md-list md-list-ordered");
      while (index < lines.length) {
        const item = /^\s*\d+[.)]\s+(.*)$/.exec(lines[index] ?? "");
        if (item === null) {
          break;
        }
        const entry = element(owner, "li", "md-list-item");
        appendInline(owner, entry, item[1] ?? "");
        list.append(entry);
        index += 1;
      }
      root.append(list);
      continue;
    }

    if (/^\s*>/.test(line)) {
      const quote = element(owner, "blockquote", "md-blockquote");
      while (index < lines.length) {
        const quoted = /^\s*>\s?(.*)$/.exec(lines[index] ?? "");
        if (quoted === null) {
          break;
        }
        const paragraph = element(owner, "p", "md-paragraph");
        appendInline(owner, paragraph, quoted[1] ?? "");
        quote.append(paragraph);
        index += 1;
      }
      root.append(quote);
      continue;
    }

    const paragraph = element(owner, "p", "md-paragraph");
    let first = true;
    while (index < lines.length) {
      const current = lines[index] ?? "";
      if (current.trim().length === 0 || isBlockStart(current)) {
        break;
      }
      if (!first) {
        paragraph.append(element(owner, "br", "md-break"));
      }
      appendInline(owner, paragraph, current);
      first = false;
      index += 1;
    }
    if (first) {
      index += 1;
      continue;
    }
    root.append(paragraph);
  }
}

const TABLE_RULE = /^\s*\|(?:\s*:?-+:?\s*\|)+\s*$/;

/** Cells of ``| a | b |``; ``\|`` is a bar inside a cell. */
function tableCells(line: string): string[] {
  return line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/)
    .map((cell) => cell.trim().replaceAll("\\|", "|"));
}

const INLINE_PATTERN =
  /(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|(__[^_\n]+__)|(\*[^*\n]+\*)|(_[^_\n]+_)|(\[([^\]\n]*)\]\(([^)\s]+)\))|(<((?:https?:\/\/|mailto:)[^>\s]+)>)/;

function appendInline(
  owner: Document,
  parent: HTMLElement,
  value: string,
): void {
  let rest = value;
  while (rest.length > 0) {
    const match = INLINE_PATTERN.exec(rest);
    if (match === null) {
      appendText(owner, parent, rest);
      return;
    }
    if (match.index > 0) {
      appendText(owner, parent, rest.slice(0, match.index));
    }
    const token = match[0];
    if (match[1] !== undefined) {
      const code = element(owner, "code", "md-code-inline");
      code.textContent = token.slice(1, -1);
      parent.append(code);
    } else if (match[2] !== undefined || match[3] !== undefined) {
      const strong = element(owner, "strong", "md-strong");
      appendInline(owner, strong, token.slice(2, -2));
      parent.append(strong);
    } else if (match[4] !== undefined || match[5] !== undefined) {
      const emphasis = element(owner, "em", "md-emphasis");
      appendInline(owner, emphasis, token.slice(1, -1));
      parent.append(emphasis);
    } else if (match[6] !== undefined) {
      const label = match[7] ?? "";
      const url = match[8] ?? "";
      if (isSafeHref(url)) {
        parent.append(anchorNode(owner, "md-link", url, label));
      } else {
        appendText(owner, parent, label);
      }
    } else if (match[9] !== undefined) {
      const url = match[10] ?? "";
      if (isSafeHref(url)) {
        parent.append(anchorNode(owner, "md-link md-autolink", url, url));
      } else {
        appendText(owner, parent, token);
      }
    } else {
      appendText(owner, parent, token);
    }
    rest = rest.slice(match.index + token.length);
  }
}

function appendText(
  owner: Document,
  parent: HTMLElement,
  value: string,
): void {
  if (value.length === 0) {
    return;
  }
  const createText = (
    owner as Document & {
      createTextNode?: (data: string) => Node;
    }
  ).createTextNode;
  if (typeof createText === "function") {
    parent.append(createText.call(owner, value));
    return;
  }
  const span = element(owner, "span", "md-text");
  span.textContent = value;
  parent.append(span);
}

function anchorNode(
  owner: Document,
  className: string,
  url: string,
  label: string,
): HTMLElement {
  const link = element(owner, "a", className);
  link.textContent = label;
  const anchor = link as HTMLElement & {
    href?: string;
    rel?: string;
    target?: string;
  };
  anchor.href = url;
  anchor.rel = "noopener noreferrer";
  anchor.target = "_blank";
  setAttribute(link, "href", url);
  setAttribute(link, "rel", "noopener noreferrer");
  setAttribute(link, "target", "_blank");
  return link;
}

function normalizeConcept(concept: ConceptRevisionView): NormalizedRevision {
  const record = asRecord(concept);
  if (record === null) {
    throw new TypeError("Concept revision must be an object");
  }
  const projectId = firstText(record, PROJECT_FIELDS) ?? "";
  const slug = firstText(record, SLUG_FIELDS);
  if (slug === null) {
    throw new TypeError("Concept revision requires a slug");
  }

  const records = revisionRecords(record);
  const value = revisionValue(record);
  let selected: RawRecord | null = value.record;
  let revision = value.number;

  if (records.length > 0) {
    if (revision === null) {
      revision = highestRevision(records);
    }
    if (selected === null) {
      selected = recordWithRevision(records, revision) ?? records[0] ?? null;
    } else {
      selected = recordWithRevision(records, revision) ?? selected;
    }
    if (revision === null && selected !== null) {
      revision = revisionOf(selected);
    }
  }

  if (revision === null) {
    revision = 1;
  }
  if (!Number.isSafeInteger(revision) || revision < 0) {
    throw new TypeError("Concept revision number must be a safe integer");
  }

  const selectedProject = selected === null
    ? projectId
    : firstText(selected, PROJECT_FIELDS) ?? projectId;
  const selectedSlug = selected === null
    ? slug
    : firstText(selected, SLUG_FIELDS) ?? slug;

  // A K05 ConceptRevision may carry its text in a nested `body` object while
  // the view DTO may already be flat. Accept both without changing the DTO.
  const nestedBody =
    (selected === null ? null : asRecord(selected["body"])) ??
    asRecord(record["body"]);

  const titleValue = firstTextFrom(
    [nestedBody, selected, record],
    TITLE_FIELDS,
  );
  const title =
    titleValue !== null && titleValue.length > 0 ? titleValue : slug;
  const summary =
    firstTextFrom([nestedBody, selected, record], SUMMARY_FIELDS) ?? "";
  const body =
    firstTextFrom([nestedBody, selected, record], BODY_FIELDS) ?? "";
  const status =
    firstTextFrom([nestedBody, selected, record], STATUS_FIELDS) ?? "";
  const revisionId = firstTextFrom(
    [selected, record],
    REVISION_ID_FIELDS,
  );
  const sources =
    sourceArray(nestedBody) ??
    sourceArray(selected) ??
    sourceArray(record) ??
    [];
  const createdAt = numberFieldFrom(
    [selected, record],
    ["created_at_epoch_ms", "createdAtEpochMs"],
  );

  return {
    projectId: selectedProject,
    slug: selectedSlug,
    revision,
    revisionId,
    title,
    summary,
    body,
    status,
    sources,
    createdAtEpochMs: createdAt,
  };
}

function revisionRecords(record: RawRecord): readonly RawRecord[] {
  const records: RawRecord[] = [];
  for (const name of HISTORY_FIELDS) {
    const value = record[name];
    if (!Array.isArray(value)) {
      continue;
    }
    for (const item of value) {
      const raw = asRecord(item);
      if (raw !== null) {
        records.push(raw);
      }
    }
    if (records.length > 0) {
      break;
    }
  }
  return records;
}

interface RevisionValue {
  readonly number: number | null;
  readonly record: RawRecord | null;
}

function revisionValue(record: RawRecord): RevisionValue {
  for (const name of ["currentRevision", "current_revision", "revision"] as const) {
    if (!(name in record)) {
      continue;
    }
    const value = record[name];
    if (typeof value === "number") {
      return { number: value, record: null };
    }
    if (typeof value === "string" && /^\d+$/.test(value.trim())) {
      return { number: Number.parseInt(value, 10), record: null };
    }
    const nested = asRecord(value);
    if (nested !== null) {
      return {
        number: revisionOf(nested),
        record: nested,
      };
    }
  }
  return {
    number: numberFieldFrom([record], REVISION_FIELDS),
    record: null,
  };
}

function revisionOf(record: RawRecord): number | null {
  const direct = numberFieldFrom([record], REVISION_FIELDS);
  if (direct !== null) {
    return direct;
  }
  for (const name of ["currentRevision", "current_revision", "revision"] as const) {
    const value = record[name];
    if (typeof value === "number" && Number.isSafeInteger(value)) {
      return value;
    }
    if (typeof value === "string" && /^\d+$/.test(value.trim())) {
      return Number.parseInt(value, 10);
    }
  }
  const nested = asRecord(record["body"]);
  if (nested !== null) {
    const bodyRevision = numberFieldFrom([nested], REVISION_FIELDS);
    if (bodyRevision !== null) {
      return bodyRevision;
    }
  }
  return null;
}

function highestRevision(records: readonly RawRecord[]): number | null {
  let highest: number | null = null;
  for (const record of records) {
    const revision = revisionOf(record);
    if (revision !== null && (highest === null || revision > highest)) {
      highest = revision;
    }
  }
  return highest;
}

function recordWithRevision(
  records: readonly RawRecord[],
  revision: number | null,
): RawRecord | null {
  if (revision === null) {
    return null;
  }
  for (const record of records) {
    if (revisionOf(record) === revision) {
      return record;
    }
  }
  return null;
}

function normalizeResearch(
  value: ResearchStateView | string | RawRecord | null | undefined,
): NormalizedResearch | null {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === "string") {
    const status = value;
    return {
      jobId: null,
      state: status,
      status,
      phase: researchPhase(status, status, false, null),
      progressPct: null,
      stage: null,
      reasonCode: null,
      message: null,
      errorCode: null,
      errorMessage: null,
      retryable: null,
      actionRequired: false,
    };
  }
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const state = firstText(record, RESEARCH_STATE_FIELDS) ?? "";
  const status = firstText(record, RESEARCH_STATUS_FIELDS) ?? "";
  const jobId = firstText(record, ["job_id", "jobId", "id"]);
  const progress = numberFieldFrom([record], RESEARCH_PROGRESS_FIELDS);
  const progressPct =
    progress === null ? null : Math.max(0, Math.min(100, Math.trunc(progress)));
  const stage = firstText(record, RESEARCH_STAGE_FIELDS);
  const reasonCode = firstText(record, RESEARCH_REASON_FIELDS);
  const errorValue = record["error"];
  const error = asRecord(errorValue);
  const errorCode = error === null
    ? typeof errorValue === "string" && errorValue.length > 0
      ? "error"
      : null
    : firstText(error, ["code", "reason_code", "reasonCode"]) ?? "error";
  const errorMessage = error === null
    ? typeof errorValue === "string" && errorValue.length > 0
      ? errorValue
      : null
    : firstText(error, ["message", "detail", "summary"]);
  const message =
    firstText(record, RESEARCH_MESSAGE_FIELDS) ?? errorMessage;
  const outcome = asRecord(record["outcome"]);
  const actionRequired =
    readBoolean(record, ["action_required", "actionRequired"]) ??
    (outcome === null
      ? false
      : readBoolean(outcome, [
          "action_required",
          "actionRequired",
          "is_action_required",
          "isActionRequired",
        ]) ??
        (firstText(outcome, ["kind", "type"]) === "action_required"));
  const retryable = error === null
    ? null
    : readBoolean(error, ["retryable"]);
  const terminal =
    readBoolean(record, ["terminal"]) ?? token(state) === "terminal";
  return {
    jobId,
    state,
    status,
    phase: researchPhase(state, status, actionRequired, errorValue, terminal),
    progressPct,
    stage,
    reasonCode,
    message,
    errorCode,
    errorMessage,
    retryable,
    actionRequired,
  };
}

function researchPhase(
  state: string,
  status: string,
  actionRequired: boolean,
  error: unknown,
  terminal = false,
): string {
  if (actionRequired) {
    return "action_required";
  }
  const normalizedStatus = token(status);
  const normalizedState = token(state);
  if (
    normalizedStatus === "succeeded" ||
    normalizedStatus === "success" ||
    normalizedStatus === "complete" ||
    normalizedStatus === "completed" ||
    normalizedStatus === "done"
  ) {
    return "succeeded";
  }
  if (
    normalizedStatus === "failed" ||
    normalizedStatus === "failure" ||
    normalizedStatus === "error" ||
    normalizedStatus === "cancelled" ||
    normalizedStatus === "canceled"
  ) {
    return "failed";
  }
  if (normalizedState === "queued" || normalizedState === "pending") {
    return "queued";
  }
  if (normalizedState === "running" || normalizedState === "in_progress") {
    return "running";
  }
  if (error !== null && error !== undefined) {
    return "failed";
  }
  if (normalizedStatus.length > 0) {
    return normalizedStatus;
  }
  if (terminal) {
    return "terminal";
  }
  if (normalizedState.length > 0) {
    return normalizedState;
  }
  return "unknown";
}

function researchLabel(research: NormalizedResearch): string {
  switch (research.phase) {
    case "queued":
      return "Research queued";
    case "running":
      return "Research running";
    case "succeeded":
      return "Research complete";
    case "failed":
      return "Research failed";
    case "action_required":
      return "Research needs your action";
    case "idle":
      return "No research job";
    default:
      return research.status.length > 0
        ? `Research ${research.status}`
        : "Research state";
  }
}

function normalizeSources(
  raw: unknown,
): readonly ConceptSourceRef[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const sources: ConceptSourceRef[] = [];
  for (const item of raw) {
    const source = normalizeSource(item);
    if (source !== null) {
      sources.push(source);
    }
  }
  return sources;
}

function normalizeSource(value: unknown): ConceptSourceRef | null {
  if (typeof value === "string") {
    return value.length === 0
      ? null
      : { url: value, title: "", label: value };
  }
  if (Array.isArray(value)) {
    const url = typeof value[0] === "string" ? value[0] : "";
    const title = typeof value[1] === "string" ? value[1] : "";
    if (url.length === 0) {
      return null;
    }
    return { url, title, label: title.length > 0 ? title : url };
  }
  const record = asRecord(value);
  if (record === null) {
    return null;
  }
  const url =
    firstText(record, ["url", "href", "link"]) ?? "";
  if (url.length === 0) {
    return null;
  }
  const title =
    firstText(record, ["title", "label", "name"]) ?? "";
  return { url, title, label: title.length > 0 ? title : url };
}

function sourceArray(
  value: RawRecord | null,
): readonly ConceptSourceRef[] | null {
  if (value === null) {
    return null;
  }
  for (const name of SOURCE_FIELDS) {
    if (!(name in value)) {
      continue;
    }
    return normalizeSources(value[name]);
  }
  return null;
}

function isBlockStart(line: string): boolean {
  return (
    /^(#{1,6})\s+/.test(line) ||
    /^\s*```/.test(line) ||
    /^\s*[-*+]\s+/.test(line) ||
    /^\s*\d+[.)]\s+/.test(line) ||
    /^\s*>/.test(line) ||
    isRule(line)
  );
}

function isRule(line: string): boolean {
  return /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line);
}

function isSafeHref(value: string): boolean {
  const url = value.trim();
  if (url.length === 0) {
    return false;
  }
  for (const char of url) {
    const code = char.codePointAt(0) ?? 0;
    if (code <= 0x20 || code === 0x7f) {
      return false;
    }
  }
  const scheme = /^([a-z][a-z0-9+.-]*):/i.exec(url);
  if (scheme === null) {
    return url.startsWith("#") || url.startsWith("/") || !url.includes(":");
  }
  const name = scheme[1]?.toLowerCase() ?? "";
  return name === "http" || name === "https" || name === "mailto";
}

function isRevisionNumber(value: unknown): value is number | string {
  return (
    (typeof value === "number" && Number.isFinite(value)) ||
    (typeof value === "string" && /^\d+$/.test(value.trim()))
  );
}

function isConceptView(value: unknown): value is ConceptRevisionView {
  const record = asRecord(value);
  if (record === null) {
    return false;
  }
  return (
    "slug" in record ||
    "concept_slug" in record ||
    "conceptSlug" in record
  );
}

function conceptKey(concept: NormalizedRevision): string {
  return `${concept.projectId}:${concept.slug}:${concept.revision}`;
}

function scopeKey(projectId: string, slug: string): string {
  return `${projectId}\u0000${slug}`;
}

function revisionKey(concept: NormalizedRevision): string {
  return `${scopeKey(concept.projectId, concept.slug)}\u0000${concept.revision}`;
}

function compareRevisions(left: IndexedRevision, right: IndexedRevision): number {
  return (
    left.normalized.revision - right.normalized.revision ||
    left.order - right.order
  );
}

function firstRecord(
  value: RawRecord,
  names: readonly string[],
): RawRecord | null {
  for (const name of names) {
    const nested = asRecord(value[name]);
    if (nested !== null) {
      return nested;
    }
    const text = value[name];
    if (typeof text === "string" && text.length > 0) {
      return { state: text };
    }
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

function firstTextFrom(
  values: readonly (RawRecord | null)[],
  names: readonly string[],
): string | null {
  for (const value of values) {
    if (value === null) {
      continue;
    }
    for (const name of names) {
      const field = value[name];
      if (typeof field === "string") {
        return field;
      }
    }
  }
  return null;
}

function numberFieldFrom(
  values: readonly (RawRecord | null)[],
  names: readonly string[],
): number | null {
  for (const value of values) {
    if (value === null) {
      continue;
    }
    for (const name of names) {
      const field = value[name];
      if (typeof field === "number" && Number.isFinite(field)) {
        return field;
      }
      if (typeof field === "string" && /^\d+$/.test(field.trim())) {
        return Number.parseInt(field, 10);
      }
    }
  }
  return null;
}

function readBoolean(
  value: RawRecord,
  names: readonly string[],
): boolean | null {
  for (const name of names) {
    const field = value[name];
    if (typeof field === "boolean") {
      return field;
    }
  }
  return null;
}

function token(value: string): string {
  return value.trim().toLowerCase().replaceAll(/[\s-]+/g, "_");
}

function element(owner: Document, tag: string, className: string): HTMLElement {
  const node = owner.createElement(tag);
  node.className = className;
  return node;
}

function setData(node: HTMLElement, name: string, value: string): void {
  const dataset = node.dataset as Record<string, string> | undefined;
  if (dataset !== undefined) {
    dataset[name] = value;
  }
}

function setAttribute(node: HTMLElement, name: string, value: string): void {
  const target = node as HTMLElement & {
    setAttribute?: (attributeName: string, attributeValue: string) => void;
  };
  if (typeof target.setAttribute === "function") {
    target.setAttribute(name, value);
  }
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
    throw new TypeError("Concept view requires a DOM root element");
  }
  return value;
}

function defaultConceptRoot(): HTMLElement {
  if (typeof document === "undefined") {
    throw new ReferenceError(
      "showConcept needs a root element when no document exists",
    );
  }
  const found = document.querySelector<HTMLElement>("#concept, [data-concept]");
  if (found !== null && typeof found.replaceChildren === "function") {
    return found;
  }
  if (
    document.body !== null &&
    typeof document.body.replaceChildren === "function"
  ) {
    return document.body;
  }
  throw new ReferenceError("No Concept host element was found");
}
