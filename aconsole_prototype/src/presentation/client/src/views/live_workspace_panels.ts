import type { CompanionLink } from "../store/companion_link";
import { DiagnosticsLink } from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";
import { ConceptPanel } from "./concept_panel";
import { ConceptView, type ConceptRevisionView } from "./concept_view";
import { DiffView, type CheckpointDiff } from "./diff_view";
import type { OpenExtensions } from "./diagnostics_view";
import { IndexPanel, type SearchHooks } from "./index_panel";
import { IndexView, type CodeSearchHit } from "./index_view";
import { PlanView, type PlanSnapshot } from "./plan_view";
import type { ShellViewOptions, WorkspaceKey, WorkspacePanelId } from "./shell_view";
import { WebPanel } from "./web_panel";
import { UsagePanel } from "./usage_panel";

interface Choice { readonly id: string; readonly title: string }
interface IndexStatus {
  readonly state: "idle" | "indexing" | "ready" | "failed";
  readonly files: number;
  readonly symbols: number;
  readonly parsed: number;
  readonly skipped: readonly string[];
  readonly updated_at_epoch_ms: number | null;
  readonly checked_at_epoch_ms?: number | null;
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
const INDEX_IDLE_MS = 10_000;

/** One line about the project index: progress, counters, or the failure. */
export function describeIndex(status: IndexStatus): string {
  if (status.state === "failed") return `Индексация не удалась: ${status.error ?? "причина неизвестна"}`;
  if (status.state === "idle") return "Проект ещё не проиндексирован.";
  if (status.state === "indexing" && status.files === 0) return "Идёт первая индексация проекта…";
  const skipped = status.skipped.length ? ` · с ошибками синтаксиса: ${status.skipped.length}` : "";
  const now = status.state === "indexing" ? " · обновляется…" : "";
  return `Файлов: ${status.files.toLocaleString("ru")} · символов: ${status.symbols.toLocaleString("ru")}${skipped}${now}`;
}

const labels = { plan: "Plan", diff: "Comparison", concepts: "Concept" } as const;
const empty = {
  plan: "No plans have been saved for this project.",
  diff: "No tracked changes in this comparison.",
  concepts: "No concepts have been saved for this project.",
  index: "No matching code found.",
} as const;

export function liveWorkspacePanels(
  client: () => WsClient, link = new DiagnosticsLink(), openExtensions: OpenExtensions = () => {},
  companion: () => CompanionLink | null = () => null,
  openPlan: () => boolean = () => false, profiles: () => readonly string[] = () => [],
  isWeb: (sessionId: string) => boolean = () => false,
): NonNullable<ShellViewOptions["panels"]> {
  return {
    plan: (host, scope) => new LivePanel(host, client(), scope, "plan"),
    diff: (host, scope) => new LivePanel(host, client(), scope, "diff"),
    concepts: (host) => new ConceptPanel(host, client(), openPlan),
    tokens: (host, scope) => new UsagePanel(host, client(), scope),
    index: (host, scope) => new IndexPanel(host, client(), scope.sessionId, link, openExtensions,
      (code, hooks) => new LivePanel(code, client(), scope, "index", hooks), profiles()),
    web: (host, scope) => new WebPanel(host, client(), scope, companion(), isWeb(scope.sessionId)),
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
  private searched = false;
  private poll: ReturnType<typeof setTimeout> | null = null;
  private indexStamp: number | null = null;
  private readonly refreshButton: HTMLButtonElement | null = null;

  constructor(
    host: HTMLElement,
    private readonly client: WsClient,
    private readonly scope: WorkspaceKey,
    private readonly panel: Exclude<WorkspacePanelId, "web" | "tokens" | "document">,
    private readonly hooks: SearchHooks | null = null,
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
      input.placeholder = "Найти файл, функцию или текст…";
      input.setAttribute("aria-label", "Найти файл, функцию или текст");
      // Clearing the field brings the code screens back.
      input.addEventListener("input", () => {
        if (input?.value !== "" || !this.searched) return;
        this.revision += 1;
        this.searched = false;
        this.status.textContent = "";
        this.content.replaceChildren();
        this.hooks?.searching(false);
        void this.readStatus(false);
      });
      button.textContent = "Найти";
      const reindex = doc.createElement("button");
      reindex.type = "button";
      reindex.className = "index-refresh";
      reindex.textContent = "↻";
      reindex.title = "Обновить индекс текущего проекта";
      reindex.setAttribute("aria-label", "Обновить индекс текущего проекта");
      reindex.addEventListener("click", () => { void this.readStatus(true); });
      this.refreshButton = reindex;
      const scope = doc.createElement("label");
      this.searchScope = doc.createElement("select");
      this.searchScope.setAttribute("aria-label", "Искать в");
      for (const [value, title] of [["project", "Проект"], ["all", "Все проекты"]]) {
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
      toolbar.append(input, scope, button, reindex);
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
    if (panel !== "index") toolbar.append(button);
    toolbar.addEventListener("submit", (event) => {
      event.preventDefault();
      void this.load(input?.value.trim() ?? this.selection);
    });
    host.append(toolbar, ...(this.indexLine ? [this.indexLine] : []), this.status, this.content);
    if (panel === "index") void this.readStatus(false);
    else void this.load(null);
  }

  /** Agents, the Web panel and other windows save plans and concepts meanwhile. */
  shown(): void {
    if (["plan", "diff", "concepts"].includes(this.panel)) void this.load(this.selection);
  }

  dispose(): void {
    this.revision += 1;
    this.disposed = true;
    if (this.poll !== null) clearTimeout(this.poll);
  }

  private async load(selection: string | null): Promise<void> {
    const revision = ++this.revision;
    this.searched = Boolean(selection);
    if (this.panel === "index") this.hooks?.searching(this.searched);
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
    if (this.disposed || !status) return;
    this.showIndex(status);
  }

  private showIndex(status: IndexStatus): void {
    if (this.indexLine) this.indexLine.textContent = describeIndex(status);
    const at = status.checked_at_epoch_ms ?? status.updated_at_epoch_ms;
    if (this.refreshButton) {
      this.refreshButton.textContent = at === null ? "↻" : `↻ ${new Date(at).toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" })}`;
    }
    // A new index revision: the code screens read again, keeping what is chosen.
    if (status.updated_at_epoch_ms !== this.indexStamp) {
      if (this.indexStamp !== null) this.hooks?.indexed();
      this.indexStamp = status.updated_at_epoch_ms;
    }
    if (this.poll !== null) clearTimeout(this.poll);
    this.poll = setTimeout(() => { void this.readStatus(false); },
      status.state === "indexing" ? INDEX_POLL_MS : INDEX_IDLE_MS);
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
        const stale = new Set(hits.filter((hit) => "outdated" in hit && hit.outdated === true)
          .map((hit) => hit.path));
        this.content.querySelectorAll<HTMLElement>(".index-hit").forEach((card) => {
          if (stale.has(card.dataset.path ?? "")) {
            const mark = card.ownerDocument.createElement("p");
            mark.className = "index-outdated";
            mark.textContent = "Файл изменился и не разобран: показан прежний текст и символы";
            card.prepend(mark);
          }
          if (this.hooks && this.searchScope?.value !== "all" && card.dataset.path) {
            const path = card.dataset.path;
            const line = Number(card.dataset.line ?? "") || undefined;
            const open = card.ownerDocument.createElement("button");
            open.type = "button";
            open.className = "index-open";
            open.textContent = "Открыть в коде";
            open.addEventListener("click", () => {
              this.hooks?.searching(false);
              this.hooks?.open(path, line);
            });
            card.append(open);
          }
          const location = card.querySelector(".index-match-location");
          const snippet = card.querySelector(".index-snippet");
          if (location === null || snippet === null) return;
          const details = card.ownerDocument.createElement("details");
          details.open = true;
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
