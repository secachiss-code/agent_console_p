import type { WsClient } from "../transport/ws_client";
import { ConceptView, type ConceptRevisionView } from "./concept_view";
import { DiffView, type CheckpointDiff } from "./diff_view";
import { IndexView, type CodeSearchHit } from "./index_view";
import { PlanView, type PlanSnapshot } from "./plan_view";
import type { ShellViewOptions, WorkspaceKey, WorkspacePanelId } from "./shell_view";
import { UsageView, type UsageTotals } from "./token_view";

interface Choice { readonly id: string; readonly title: string }
interface IndexStatus {
  readonly state: "idle" | "indexing" | "ready" | "failed";
  readonly files: number;
  readonly symbols: number;
  readonly parsed: number;
  readonly skipped: readonly string[];
  readonly updated_at_epoch_ms: number | null;
  readonly duration_ms: number | null;
  readonly error: string | null;
}
interface PanelResult {
  readonly choices?: readonly Choice[];
  readonly selected?: string | null;
  readonly empty?: string;
  readonly notice?: string;
  readonly status?: IndexStatus;
  readonly data: unknown;
}

type ProjectHit = CodeSearchHit & {
  readonly project_id: string;
  readonly project_name: string;
  readonly project_root: string;
};

const INDEX_POLL_MS = 1000;

/** One line about the project index: progress, counters, or the failure. */
export function describeIndex(status: IndexStatus): string {
  if (status.state === "failed") return `Indexing failed: ${status.error ?? "unknown error"}`;
  if (status.state === "indexing") return "Indexing the project…";
  if (status.state === "idle") return "The project has not been indexed yet.";
  const when = status.updated_at_epoch_ms === null ? ""
    : ` · updated ${new Date(status.updated_at_epoch_ms).toLocaleTimeString()}`;
  const skipped = status.skipped.length ? ` · ${status.skipped.length} files with syntax errors` : "";
  return `Indexed ${status.files.toLocaleString()} files · ${status.symbols.toLocaleString()} symbols${when}${skipped}`;
}

const labels = { plan: "Plan", diff: "Comparison", concepts: "Concept", tokens: "Scope" } as const;
const empty = {
  plan: "No plans have been saved for this project.",
  diff: "No tracked changes in this comparison.",
  concepts: "No concepts have been saved for this project.",
  tokens: "No token usage has been recorded for this session.",
  index: "No matching code found.",
} as const;

export function liveWorkspacePanels(client: () => WsClient): NonNullable<ShellViewOptions["panels"]> {
  return {
    plan: (host, scope) => new LivePanel(host, client(), scope, "plan"),
    diff: (host, scope) => new LivePanel(host, client(), scope, "diff"),
    concepts: (host, scope) => new LivePanel(host, client(), scope, "concepts"),
    tokens: (host, scope) => new LivePanel(host, client(), scope, "tokens"),
    index: (host, scope) => new LivePanel(host, client(), scope, "index"),
  };
}

function messageOf(error: unknown): string {
  return error && typeof error === "object" && "message" in error
    ? String(error.message) : String(error);
}

class LivePanel {
  private readonly content: HTMLElement;
  private readonly status: HTMLElement;
  private readonly select: HTMLSelectElement | null;
  private selection: string | null = null;
  private revision = 0;
  private readonly indexLine: HTMLElement | null = null;
  private readonly searchScope: HTMLSelectElement | null = null;
  private disposed = false;
  private poll: ReturnType<typeof setTimeout> | null = null;

  constructor(
    host: HTMLElement,
    private readonly client: WsClient,
    private readonly scope: WorkspaceKey,
    private readonly panel: WorkspacePanelId,
  ) {
    const doc = host.ownerDocument;
    const toolbar = doc.createElement("form");
    toolbar.className = "workspace-toolbar";
    this.content = doc.createElement("div");
    this.status = doc.createElement("p");
    this.status.className = "workspace-status";
    this.status.setAttribute("role", "status");
    const button = doc.createElement("button");
    button.type = "submit";
    let input: HTMLInputElement | null = null;
    this.select = null;
    if (panel === "index") {
      input = doc.createElement("input");
      input.type = "search";
      input.required = true;
      input.maxLength = 256;
      input.placeholder = "Search code";
      input.setAttribute("aria-label", "Search code");
      button.textContent = "Search";
      const reindex = doc.createElement("button");
      reindex.type = "button";
      reindex.textContent = "Reindex";
      reindex.addEventListener("click", () => { void this.readStatus(true); });
      const scope = doc.createElement("label");
      scope.textContent = "Search in";
      this.searchScope = doc.createElement("select");
      for (const [value, title] of [["project", "Current project"], ["all", "All projects"]]) {
        const option = doc.createElement("option");
        option.value = value ?? "";
        option.textContent = title ?? "";
        this.searchScope.append(option);
      }
      this.searchScope.addEventListener("change", () => {
        if (input?.value.trim()) void this.load(input.value.trim());
      });
      scope.append(this.searchScope);
      this.indexLine = doc.createElement("p");
      this.indexLine.className = "index-progress";
      toolbar.append(input, scope, reindex);
    } else {
      button.textContent = "Refresh";
      const label = doc.createElement("label");
      label.textContent = labels[panel];
      this.select = doc.createElement("select");
      this.select.disabled = true;
      label.append(this.select);
      toolbar.append(label);
      this.select.addEventListener("change", () => { void this.load(this.select?.value ?? null); });
    }
    toolbar.append(button);
    toolbar.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.load(input?.value.trim() ?? this.selection);
    });
    host.append(toolbar, ...(this.indexLine ? [this.indexLine] : []), this.status, this.content);
    if (panel === "index") void this.readStatus(false);
    else void this.load(null);
  }

  dispose(): void {
    this.revision += 1;
    this.disposed = true;
    if (this.poll !== null) clearTimeout(this.poll);
  }

  private async load(selection: string | null): Promise<void> {
    const revision = ++this.revision;
    this.status.textContent = "Loading…";
    try {
      const result = await this.client.request("workspace.readPanel", {
        session_id: this.scope.sessionId, panel: this.panel, selection,
        ...(this.searchScope ? { scope: this.searchScope.value } : {}),
      }) as PanelResult;
      if (revision !== this.revision) return;
      if (result.status) this.showIndex(result.status);
      this.selection = result.selected ?? selection;
      this.updateChoices(result.choices ?? []);
      this.content.replaceChildren();
      this.status.textContent = this.render(result.data) ? result.notice ?? ""
        : [result.empty ?? empty[this.panel], this.panel === "index" ? result.notice : ""]
          .filter(Boolean).join(" ");
    } catch (error) {
      if (revision === this.revision) {
        this.content.replaceChildren();
        this.status.textContent = messageOf(error);
      }
    }
  }

  /** Read the index progress; only ``reindex`` starts a pass. Search results stay as they are. */
  private async readStatus(reindex: boolean): Promise<void> {
    let status: IndexStatus | undefined;
    try {
      ({ status } = await this.client.request("workspace.readPanel", {
        session_id: this.scope.sessionId, panel: this.panel, selection: null, reindex,
      }) as PanelResult);
    } catch (error) {
      if (!this.disposed && this.indexLine) {
        this.indexLine.textContent = `Could not read the index status: ${messageOf(error)}`;
      }
    }
    if (status && !this.disposed) this.showIndex(status);
  }

  private showIndex(status: IndexStatus): void {
    if (this.indexLine) this.indexLine.textContent = describeIndex(status);
    if (this.poll !== null) clearTimeout(this.poll);
    this.poll = status.state === "indexing"
      ? setTimeout(() => { void this.readStatus(false); }, INDEX_POLL_MS) : null;
  }

  private updateChoices(choices: readonly Choice[]): void {
    if (this.select === null) return;
    const select = this.select;
    const options = choices.map(({ id, title }) => {
      const option = select.ownerDocument.createElement("option");
      option.value = id;
      option.textContent = title;
      return option;
    });
    select.replaceChildren(...options);
    select.disabled = options.length === 0;
    if (options.some((option) => option.value === this.selection) && this.selection !== null) {
      select.value = this.selection;
    }
  }

  /** Equal paths of different projects stay apart: each project has its own section. */
  private renderProjects(hits: readonly ProjectHit[]): void {
    for (const projectId of new Set(hits.map((hit) => hit.project_id))) {
      const own = hits.filter((hit) => hit.project_id === projectId);
      const section = this.content.ownerDocument.createElement("section");
      section.className = "index-project-hits";
      section.dataset.projectId = projectId;
      new IndexView(section).render(own);
      const title = section.querySelector(".index-title");
      if (title && own[0]) title.textContent = `${own[0].project_name} · ${own[0].project_root}`;
      this.content.append(section);
    }
  }

  private render(data: unknown): boolean {
    if (data === null || data === undefined) return false;
    switch (this.panel) {
      case "plan": {
        const view = new PlanView(this.content);
        view.render(data as PlanSnapshot);
        const focus = (target: EventTarget | null) => {
          if (!(target instanceof Element)) return;
          const node = target.closest<HTMLElement>(".plan-node[data-node-id]");
          if (node?.dataset.nodeId && view.select(node.dataset.nodeId)) {
            this.content.querySelector<HTMLElement>('.plan-node[data-focus="true"]')?.focus();
          }
        };
        this.content.onclick = (event) => focus(event.target);
        this.content.onkeydown = (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            focus(event.target);
          }
        };
        return true;
      }
      case "concepts": new ConceptView(this.content).showConcept(data as ConceptRevisionView); return true;
      case "tokens": {
        const query = this.selection === "all" ? { dimension: "project" }
          : this.selection === "project"
            ? { dimension: "project", projectId: this.scope.projectId }
            : { dimension: "session", ...this.scope };
        new UsageView(this.content).render(query, data as UsageTotals);
        this.content.querySelector(".usage-dimensions")?.remove();
        if (this.selection === "all") this.content.querySelector(".usage-scope")?.remove();
        return true;
      }
      case "diff": {
        const diff = data as CheckpointDiff;
        if (!diff.checkpoint_id || !diff.diff) return false;
        const view = new DiffView(this.content);
        const rendered = view.showDiff(view.select(diff.checkpoint_id), diff);
        if (rendered && diff.checkpoint_id === "worktree") {
          const heading = this.content.querySelector(".diff-title");
          if (heading) heading.textContent = "Working tree against HEAD";
          this.content.querySelectorAll(".diff-checkpoint-id, .diff-ref").forEach((el) => el.remove());
        }
        return rendered;
      }
      case "index": {
        const hits = data as readonly CodeSearchHit[];
        if (hits.length === 0) return false;
        if (this.searchScope?.value === "all") this.renderProjects(hits as readonly ProjectHit[]);
        else new IndexView(this.content).render(hits);
        this.content.querySelectorAll(".index-status, .index-project, .index-diagnostics")
          .forEach((node) => node.remove());
        this.content.querySelectorAll(".index-hit").forEach((card) => {
          const location = card.querySelector(".index-match-location");
          const snippet = card.querySelector(".index-snippet");
          if (location === null || snippet === null) return;
          const details = card.ownerDocument.createElement("details");
          const summary = card.ownerDocument.createElement("summary");
          summary.textContent = location.textContent;
          details.append(summary, snippet);
          location.replaceWith(details);
        });
        return true;
      }
    }
  }
}
