import type { WsClient } from "../../transport/ws_client";
import { segmented } from "../../ui/glass";
import { button, el } from "../diagnostics/dom";
import { CodeChangesView } from "./code_changes_view";
import { CodeGitView } from "./code_git_view";
import { CodeMapView } from "./code_map_view";
import type { CodeScreen, Comparison } from "./code_types";

const TITLES: Readonly<Record<CodeScreen, string>> = { overview: "Обзор", diff: "DIFF", git: "Git" };

/**
 * The «Код» section: «Обзор», «DIFF» and «Git». ``switcher`` is the second
 * capsule of the top row; the screens live in ``element``. A jump from one
 * screen to another can be undone with «Назад», which restores the screen.
 */
export class CodeView {
  readonly element: HTMLElement;
  readonly switcher: HTMLElement;
  private readonly doc: Document;
  private readonly overview: CodeMapView;
  private readonly changes: CodeChangesView;
  private readonly git: CodeGitView;
  private readonly back: HTMLButtonElement;
  private screen: CodeScreen = "overview";
  private previous: CodeScreen | null = null;
  private readonly loaded = new Set<CodeScreen>();

  constructor(doc: Document, client: WsClient, sessionId: string) {
    this.doc = doc;
    this.element = el(doc, "div", "code-view");
    this.switcher = segmented<CodeScreen>(doc, "Экран кода",
      [["overview", TITLES.overview], ["diff", TITLES.diff], ["git", TITLES.git]],
      this.screen, (screen) => { this.previous = null; this.show(screen); });
    this.switcher.dataset.current = TITLES.overview;
    this.overview = new CodeMapView(doc, client, sessionId);
    this.changes = new CodeChangesView(doc, client, sessionId, (path, line) => { this.openFile(path, line); });
    this.git = new CodeGitView(doc, client, sessionId, (comparison) => { this.openDiff(comparison); });
    this.back = button(doc, "← Назад", () => {
      const to = this.previous;
      this.previous = null;
      if (to) this.show(to);
    }, "code-back");
    this.back.hidden = true;
    this.element.append(this.back, this.overview.element, this.changes.element, this.git.element);
    this.show("overview");
  }

  /** The index changed: the open screen reads again and keeps its selection. */
  refresh(): void {
    this.loaded.clear();
    this.load(this.screen);
  }

  openFile(path: string, line?: number): void {
    this.jump("overview");
    this.overview.openFile(path, line);
  }

  openDiff(comparison: Comparison, path = ""): void {
    this.jump("diff", false);
    this.loaded.add("diff");
    void this.changes.show(comparison, path);
  }

  private jump(screen: CodeScreen, load = true): void {
    if (screen !== this.screen) this.previous = this.screen;
    this.show(screen, load);
  }

  private show(screen: CodeScreen, load = true): void {
    this.screen = screen;
    this.switcher.querySelectorAll<HTMLElement>("[role=radio]").forEach((item) => {
      const on = item.dataset.value === screen;
      item.setAttribute("aria-checked", String(on));
      item.tabIndex = on ? 0 : -1;
    });
    this.switcher.dataset.current = TITLES[screen];
    this.overview.element.hidden = screen !== "overview";
    this.changes.element.hidden = screen !== "diff";
    this.git.element.hidden = screen !== "git";
    this.back.hidden = this.previous === null;
    this.back.textContent = this.previous ? `← ${TITLES[this.previous]}` : "← Назад";
    if (load) this.load(screen);
  }

  private load(screen: CodeScreen): void {
    if (this.loaded.has(screen)) return;
    this.loaded.add(screen);
    if (screen === "overview") void this.overview.reload();
    else if (screen === "diff") void this.changes.reload();
    else void this.git.reload();
  }
}
