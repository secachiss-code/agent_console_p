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
  readonly status?: IndexStatus;
  readonly data: unknown;
}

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

class LivePanel {
  private readonly content: HTMLElement;
  private readonly status: HTMLElement;
  private readonly select: HTMLSelectElement | null;
  private selection: string | null = null;
  private revision = 0;
  private readonly indexLine: HTMLElement | null = null;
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
      reindex.addEventListener("click", () => { void this.load(null); });
      this.indexLine = doc.createElement("p");
      this.indexLine.className = "index-progress";
      toolbar.append(input, reindex);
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
    void this.load(null);
  }

  dispose(): void {
    this.revision += 1;
    if (this.poll !== null) clearTimeout(this.poll);
  }

  private async load(selection: string | null): Promise<void> {
    const revision = ++this.revision;
    this.status.textContent = "Loading…";
    try {
      const result = await this.client.request("workspace.readPanel", {
        session_id: this.scope.sessionId, panel: this.panel, selection,
      }) as PanelResult;
      if (revision !== this.revision) return;
      if (result.status && this.indexLine) this.showIndex(result.status, selection);
      this.selection = result.selected ?? selection;
      this.updateChoices(result.choices ?? []);
      this.content.replaceChildren();
      const statusOnly = this.panel === "index" && !selection;
      this.status.textContent = this.render(result.data) || statusOnly
        ? "" : result.empty ?? empty[this.panel];
    } catch (error) {
      if (revision === this.revision) {
        this.content.replaceChildren();
        this.status.textContent = error && typeof error === "object" && "message" in error
          ? String(error.message) : String(error);
      }
    }
  }

  private showIndex(status: IndexStatus, selection: string | null): void {
    if (this.indexLine) this.indexLine.textContent = describeIndex(status);
    if (this.poll !== null) clearTimeout(this.poll);
    this.poll = status.state === "indexing"
      ? setTimeout(() => { void this.load(selection); }, INDEX_POLL_MS) : null;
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
        const query = this.selection === "project"
          ? { dimension: "project", projectId: this.scope.projectId }
          : { dimension: "session", ...this.scope };
        new UsageView(this.content).render(query, data as UsageTotals);
        this.content.querySelector(".usage-dimensions")?.remove();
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
        new IndexView(this.content).render(hits);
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
