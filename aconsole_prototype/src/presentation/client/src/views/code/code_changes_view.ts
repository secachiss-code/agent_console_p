import type { WsClient } from "../../transport/ws_client";
import { messageOf } from "../../store/project_state_follower";
import { segmented } from "../../ui/glass";
import { afterPress } from "../../ui/press_gate";
import { button, el } from "../diagnostics/dom";
import {
  type ChangedFile, type ChangeList, type ChangeMode, type Comparison, type GitOverview, type Patch,
  readCode, ROLE_TITLES, shortTime, STATUS_TITLES, option,
} from "./code_types";
import { patchStats, renderPatch } from "./patch_view";

type Tab = "worktree" | "staged" | "between";
const GROUPS = ["source", "test", "ci"] as const;

/**
 * «Код → DIFF»: the entry point is a file. Changed, new, removed and renamed
 * files grouped by role, the latest detected change first; the patch of the
 * chosen one beside them. Git comparisons open here with their context.
 */
export class CodeChangesView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly tabs: HTMLElement;
  private readonly versions: HTMLElement;
  private readonly heading: HTMLElement;
  private readonly list: HTMLElement;
  private readonly patch: HTMLElement;
  private comparison: Comparison = { mode: "worktree" };
  private files: readonly ChangedFile[] = [];
  private chosen = "";
  private request = 0;
  private refs: readonly string[] = [];

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly openFile: (path: string, line?: number) => void,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "code-changes");
    this.element.setAttribute("aria-label", "Изменения");
    const tools = el(doc, "div", "code-tools");
    this.tabs = segmented<Tab>(doc, "Сравнение", [["worktree", "Рабочие файлы"], ["staged", "К коммиту"],
      ["between", "Между версиями"]], "worktree", (tab) => { void this.choose(tab); });
    this.versions = el(doc, "div", "code-versions");
    this.versions.hidden = true;
    tools.append(this.tabs, this.versions,
      button(doc, "Сравнить с HEAD", () => { void this.show({ mode: "head" }); }, "diag-small"));
    this.heading = el(doc, "p", "diag-muted code-compare-title");
    const body = el(doc, "div", "code-changes-body");
    this.list = el(doc, "nav", "code-change-list");
    this.list.setAttribute("aria-label", "Изменённые файлы");
    this.patch = el(doc, "section", "code-patch-box");
    this.patch.setAttribute("aria-label", "Правка файла");
    body.append(this.list, this.patch);
    this.element.append(tools, this.heading, body);
  }

  /** Open a comparison from Git, a session or a fix; ``path`` chooses the file. */
  async show(comparison: Comparison, path = ""): Promise<void> {
    this.comparison = comparison;
    this.chosen = path;
    await this.reload();
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    const { mode, target, base, parent } = this.comparison;
    try {
      const found = await readCode<ChangeList>(this.client, this.sessionId, {
        view: "changes", ...(this.comparison.mode === "worktree" ? {} : { mode }),
        ...(target ? { target } : {}), ...(base ? { base } : {}), ...(parent ? { parent } : {}),
      });
      if (request !== this.request) return;
      afterPress(this.doc, "code-changes", () => { this.draw(found); });
    } catch (error) {
      if (request === this.request) this.list.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
    }
  }

  private async choose(tab: Tab): Promise<void> {
    this.versions.hidden = tab !== "between";
    if (tab !== "between") {
      await this.show({ mode: tab });
      return;
    }
    if (!this.refs.length) {
      const git = await readCode<GitOverview>(this.client, this.sessionId, { view: "git" });
      this.refs = (git.refs ?? []).map((ref) => ref.name);
    }
    const doc = this.doc;
    const pick = (label: string, value: string) => {
      const select = el(doc, "select");
      select.setAttribute("aria-label", label);
      for (const name of this.refs) select.append(option(doc, name, name));
      select.value = value;
      return select;
    };
    const base = pick("База", this.refs.find((name) => /(^|\/)(main|master)$/.test(name)) ?? this.refs[0] ?? "");
    const target = pick("Версия", this.refs[0] ?? "");
    const apply = () => { void this.show({ mode: "between", base: base.value, target: target.value }); };
    base.addEventListener("change", apply);
    target.addEventListener("change", apply);
    this.versions.replaceChildren(base, el(doc, "span", "diag-muted", "→"), target);
    apply();
  }

  private draw(found: ChangeList): void {
    const doc = this.doc;
    this.files = [...found.files].sort((a, b) => (b.detected_at_ms ?? 0) - (a.detected_at_ms ?? 0)
      || a.path.localeCompare(b.path));
    this.heading.textContent = this.title(found);
    const tab: Tab = this.comparison.mode === "staged" ? "staged"
      : this.comparison.mode === "between" ? "between" : "worktree";
    this.tabs.querySelectorAll<HTMLElement>("[role=radio]").forEach((item) => {
      item.setAttribute("aria-checked", String(item.dataset.value === tab && ["worktree", "staged", "between"]
        .includes(this.comparison.mode)));
    });
    if (!this.files.length) {
      this.list.replaceChildren(el(doc, "p", "diag-empty", found.empty ?? "Изменений нет."));
      this.patch.replaceChildren();
      return;
    }
    const sections: HTMLElement[] = [];
    for (const group of [...GROUPS, "other"] as const) {
      const own = this.files.filter((file) => group === "other"
        ? !GROUPS.includes((file.role ?? "") as typeof GROUPS[number]) : file.role === group);
      if (!own.length) continue;
      const box = el(doc, "section", "code-change-group");
      box.append(el(doc, "h4", "", `${group === "other" ? "Другое" : ROLE_TITLES[group]} · ${own.length}`));
      const list = el(doc, "ul");
      for (const file of own) list.append(this.row(file));
      box.append(list);
      sections.push(box);
    }
    this.list.replaceChildren(...sections);
    if (!this.files.some((file) => file.path === this.chosen)) this.chosen = this.files[0]?.path ?? "";
    void this.openPatch(this.chosen);
  }

  private title(found: ChangeList): string {
    const { mode, target, base, title } = this.comparison;
    if (title) return title;
    const words: Record<ChangeMode, string> = {
      worktree: "Рабочие файлы против Git-индекса", staged: "Git-индекс против HEAD",
      head: "Рабочие файлы против HEAD", commit: `Коммит ${(target ?? "").slice(0, 10)} против родителя`,
      between: `${target ?? ""} от общего предка с ${base ?? ""}`,
      local: "Локальный снимок при первой индексации против текущей версии",
    };
    return found.repository === false ? words.local : words[found.mode] ?? words[mode];
  }

  private row(file: ChangedFile): HTMLElement {
    const doc = this.doc;
    const item = el(doc, "li");
    const pick = button(doc, "", () => { void this.openPatch(file.path); }, "code-change");
    pick.dataset.path = file.path;
    pick.setAttribute("aria-current", String(file.path === this.chosen));
    const name = file.path.split("/").pop() ?? file.path;
    const status = el(doc, "span", "code-status", file.status);
    status.dataset.status = file.status;
    status.title = STATUS_TITLES[file.status] ?? file.status;
    pick.append(status, el(doc, "span", "code-change-name", name));
    pick.title = `${file.old_path ? `${file.old_path} → ` : ""}${file.path} · ${STATUS_TITLES[file.status] ?? ""}` +
      (file.detected_at_ms ? ` · обнаружено ${shortTime(file.detected_at_ms)}` : "");
    pick.append(el(doc, "span", "diag-num code-change-stat", file.binary ? "двоичный"
      : file.added === undefined ? "" : `+${file.added ?? 0} −${file.removed ?? 0}`));
    item.append(pick);
    return item;
  }

  private async openPatch(path: string): Promise<void> {
    if (!path) return;
    this.chosen = path;
    this.list.querySelectorAll<HTMLElement>(".code-change").forEach((row) => {
      row.setAttribute("aria-current", String(row.dataset.path === path));
    });
    const doc = this.doc;
    const { mode, target, base, parent } = this.comparison;
    const request = this.request;
    try {
      const found = await readCode<Patch>(this.client, this.sessionId, {
        view: "patch", path, ...(mode === "worktree" ? {} : { mode }),
        ...(target ? { target } : {}), ...(base ? { base } : {}), ...(parent ? { parent } : {}),
      });
      if (request !== this.request || path !== this.chosen) return;
      const stats = patchStats(found.diff);
      const head = el(doc, "header", "code-patch-head");
      head.append(el(doc, "h3", "code-file-path", path), el(doc, "span", "diag-num", `+${stats.added} −${stats.removed}`),
        button(doc, "Открыть в коде", () => { this.openFile(path); }, "diag-link"));
      const parts: HTMLElement[] = [head];
      if (found.note) parts.push(el(doc, "p", "diag-muted", found.note));
      if (found.diff) parts.push(renderPatch(doc, found.diff));
      else if (!found.note) parts.push(el(doc, "p", "diag-muted", "Содержимое не изменилось."));
      if (found.truncated) parts.push(el(doc, "p", "diag-warning", "Сравнение большое: показано начало."));
      this.patch.replaceChildren(...parts);
    } catch (error) {
      this.patch.replaceChildren(el(doc, "p", "diag-empty", messageOf(error)));
    }
  }
}
