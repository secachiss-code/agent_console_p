import type { WsClient } from "../../transport/ws_client";
import { messageOf } from "../../store/project_state_follower";
import { afterPress } from "../../ui/press_gate";
import { button, el } from "../diagnostics/dom";
import {
  type ChangeList, type Comparison, type GitOverview, type GitRef, type GitRow, number, readCode,
  ROLE_TITLES, shortTime, option,
} from "./code_types";

/**
 * «Код → Git»: the entry point is a branch or a commit. Read-only: status,
 * local and remote branches, the graph of commits and what one commit holds.
 * Every comparison opens in «DIFF».
 */
export class CodeGitView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly status: HTMLElement;
  private readonly branches: HTMLElement;
  private readonly history: HTMLElement;
  private readonly commit: HTMLElement;
  private data: GitOverview | null = null;
  private target = "";
  private chosen = "";
  private request = 0;

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly openDiff: (comparison: Comparison) => void,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "code-git");
    this.element.setAttribute("aria-label", "Git");
    this.status = el(doc, "p", "code-git-status");
    const body = el(doc, "div", "code-git-body");
    this.branches = el(doc, "nav", "code-git-column");
    this.branches.setAttribute("aria-label", "Ветки");
    this.history = el(doc, "section", "code-git-column code-git-history");
    this.history.setAttribute("aria-label", "История");
    this.commit = el(doc, "section", "code-git-column");
    this.commit.setAttribute("aria-label", "Выбранный коммит");
    body.append(this.branches, this.history, this.commit);
    this.element.append(this.status, body);
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    try {
      const data = await readCode<GitOverview>(this.client, this.sessionId,
        { view: "git", ...(this.target ? { target: this.target } : {}) });
      if (request !== this.request) return;
      afterPress(this.doc, "code-git", () => { this.data = data; this.draw(); });
    } catch (error) {
      if (request === this.request) this.status.textContent = messageOf(error);
    }
  }

  private draw(): void {
    const doc = this.doc;
    const data = this.data;
    if (data === null) return;
    if (!data.repository) {
      this.status.textContent = "Папка не под Git. Изменения видны в «DIFF» по локальному снимку.";
      for (const part of [this.branches, this.history, this.commit]) part.replaceChildren();
      return;
    }
    const notes = [data.detached ? `⎇ отсоединённый HEAD ${(data.head ?? "").slice(0, 10)}` : `⎇ ${data.branch ?? ""}`];
    if (data.empty) notes.push("коммитов пока нет");
    if (data.merging) notes.push("идёт слияние");
    if (data.conflicts?.length) notes.push(`конфликтов: ${data.conflicts.length}`);
    if (data.linked_worktree) notes.push("дополнительное рабочее дерево");
    notes.push(`проверено ${shortTime(Date.now())}`);
    this.status.textContent = notes.join(" · ");
    this.drawBranches(data.refs ?? []);
    this.drawHistory(data.history ?? []);
    if (!this.chosen) this.commit.replaceChildren(el(doc, "p", "diag-muted", "Выберите коммит в истории."));
  }

  private drawBranches(refs: readonly GitRef[]): void {
    const doc = this.doc;
    const groups: [string, readonly GitRef[]][] = [["Локальные", refs.filter((ref) => !ref.remote)],
      ["Удалённые", refs.filter((ref) => ref.remote)]];
    const parts: HTMLElement[] = [el(doc, "h4", "", "Ветки")];
    for (const [title, own] of groups) {
      if (!own.length) continue;
      parts.push(el(doc, "p", "diag-muted", title));
      const list = el(doc, "ul", "code-git-list");
      for (const ref of own) {
        const item = el(doc, "li");
        const pick = button(doc, `${ref.current ? "● " : ""}${ref.name}`, () => {
          this.target = ref.current ? "" : ref.name;
          this.chosen = "";
          void this.reload();
        }, "code-git-ref");
        pick.setAttribute("aria-current", String(this.target ? this.target === ref.name : ref.current));
        if (ref.track) pick.title = ref.track;
        item.append(pick);
        if (!ref.current) {
          item.append(button(doc, "Сравнить", () => {
            const base = (this.data?.refs ?? []).find((other) => other.current)?.name ?? "HEAD";
            this.openDiff({ mode: "between", target: ref.name, base });
          }, "diag-link code-git-compare"));
        }
        list.append(item);
      }
      parts.push(list);
    }
    this.branches.replaceChildren(...parts);
  }

  private drawHistory(rows: readonly GitRow[]): void {
    const doc = this.doc;
    const list = el(doc, "ol", "code-git-log");
    for (const row of rows) {
      const item = el(doc, "li", "code-git-row");
      const graph = el(doc, "span", "code-git-graph", row.graph);
      graph.setAttribute("aria-hidden", "true");
      if (!row.oid) {
        item.append(graph);
        list.append(item);
        continue;
      }
      const oid = row.oid;
      const pick = button(doc, "", () => { void this.openCommit(row); }, "code-git-commit");
      pick.setAttribute("aria-current", String(oid === this.chosen));
      pick.dataset.oid = oid;
      pick.append(graph, el(doc, "span", "diag-code", oid.slice(0, 8)),
        el(doc, "span", "code-git-subject", row.subject ?? ""));
      for (const ref of row.refs ?? []) pick.append(el(doc, "span", "code-git-tag", ref.replace("HEAD -> ", "")));
      item.append(pick);
      list.append(item);
    }
    this.history.replaceChildren(el(doc, "h4", "", this.target ? `История ${this.target}` : "История"),
      rows.length ? list : el(doc, "p", "diag-muted", "Коммитов нет."));
  }

  private async openCommit(row: GitRow, parent = 1): Promise<void> {
    const doc = this.doc;
    const oid = row.oid ?? "";
    this.chosen = oid;
    this.history.querySelectorAll<HTMLElement>(".code-git-commit").forEach((item) => {
      item.setAttribute("aria-current", String(item.dataset.oid === oid));
    });
    const head = [el(doc, "h4", "", row.subject ?? oid),
      el(doc, "p", "diag-muted", `${row.author ?? ""} · ${shortTime(row.at_ms)} · ${oid.slice(0, 12)}`)];
    this.commit.replaceChildren(...head, el(doc, "p", "diag-loading", "Загрузка…"));
    try {
      const found = await readCode<ChangeList>(this.client, this.sessionId,
        { view: "changes", mode: "commit", target: oid, parent });
      if (this.chosen !== oid) return;
      const counts = new Map<string, number>();
      let added = 0;
      let removed = 0;
      for (const file of found.files) {
        const role = file.role || "other";
        counts.set(role, (counts.get(role) ?? 0) + 1);
        added += file.added ?? 0;
        removed += file.removed ?? 0;
      }
      const parts: HTMLElement[] = [...head,
        el(doc, "p", "", [...counts].map(([role, count]) => `${ROLE_TITLES[role] ?? role} ${count}`).join(" · ")),
        el(doc, "p", "diag-num", `+${number(added)} −${number(removed)} · файлов ${found.files.length}`)];
      const parents = row.parents ?? [];
      if (parents.length > 1) {
        const select = el(doc, "select");
        select.setAttribute("aria-label", "Родитель слияния");
        parents.forEach((id, index) => select.append(option(doc, `Родитель ${index + 1} · ${id.slice(0, 8)}`, String(index + 1))));
        select.value = String(parent);
        select.addEventListener("change", () => { void this.openCommit(row, Number(select.value)); });
        parts.push(select);
      }
      parts.push(button(doc, "Открыть в DIFF", () => {
        this.openDiff({ mode: "commit", target: oid, parent, title: `${oid.slice(0, 10)} · ${row.subject ?? ""}` });
      }, "diag-primary diag-small"));
      this.commit.replaceChildren(...parts);
    } catch (error) {
      this.commit.replaceChildren(...head, el(doc, "p", "diag-reason", messageOf(error)));
    }
  }
}
