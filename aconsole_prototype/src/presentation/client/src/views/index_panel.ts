import type { ProjectStatus } from "../contracts/project_state";
import {
  describeCoverage, type DiagnosticsFilter, type DiagnosticsLink,
} from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";
import { attachSegmentThumb } from "../ui/glass";
import { CodeView } from "./code/code_view";
import { DiagnosticsView, type OpenExtensions } from "./diagnostics_view";

export interface IndexSearch {
  dispose(): void;
}
/** The search tells when it is shown, when the index changed, and which hit to open. */
export interface SearchHooks {
  searching(active: boolean): void;
  indexed(): void;
  open(path: string, line?: number): void;
}
export type CreateSearch = (host: HTMLElement, hooks: SearchHooks) => IndexSearch;

/**
 * The Index panel. The top row holds two capsules: «Код / Диагностика» and
 * the screens of the active section. Search sits under them; while a search
 * is shown it takes the place of the code screens.
 */
export class IndexPanel {
  private readonly code: HTMLElement;
  private readonly diagnostics: HTMLElement;
  private readonly tabs: readonly [HTMLButtonElement, HTMLButtonElement];
  private readonly slot: HTMLElement;
  private readonly search: IndexSearch;
  private readonly codeView: CodeView;
  private readonly view: DiagnosticsView;
  private readonly unlink: () => void;
  private readonly count: HTMLElement;
  private readonly health: HTMLElement;

  constructor(
    host: HTMLElement, client: WsClient, sessionId: string, link: DiagnosticsLink,
    openExtensions: OpenExtensions, createSearch: CreateSearch, profiles: readonly string[] = [],
  ) {
    const doc = host.ownerDocument;
    const top = doc.createElement("div");
    top.className = "index-topbar";
    const bar = doc.createElement("div");
    bar.className = "index-tabs segmented-control index-capsule";
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Index");
    const tab = (title: string, act: () => void): HTMLButtonElement => {
      const button = doc.createElement("button");
      button.type = "button";
      button.className = "segmented-item";
      button.textContent = title;
      button.addEventListener("click", act);
      return button;
    };
    this.tabs = [tab("Код", () => { this.select(false); }),
      tab("Диагностика", () => { this.select(true); })];
    this.tabs[1].dataset.tab = "diagnostics";
    this.count = doc.createElement("span");
    this.count.className = "index-count";
    this.health = doc.createElement("span");
    this.health.className = "index-health";
    this.tabs[1].append(this.count, this.health);
    bar.append(...this.tabs);
    this.slot = doc.createElement("div");
    this.slot.className = "index-screens";
    top.append(bar, this.slot);
    this.code = doc.createElement("div");
    this.code.className = "index-code";
    this.diagnostics = doc.createElement("div");
    this.diagnostics.className = "diagnostics";
    host.append(top, this.code, this.diagnostics);
    const searchHost = doc.createElement("div");
    searchHost.className = "index-search";
    this.codeView = new CodeView(doc, client, sessionId);
    this.code.append(searchHost, this.codeView.element);
    this.search = createSearch(searchHost, {
      searching: (active) => { this.codeView.element.hidden = active; },
      indexed: () => { this.codeView.refresh(); },
      open: (path, line) => { this.codeView.openFile(path, line); },
    });
    this.view = new DiagnosticsView(this.diagnostics, client, sessionId,
      (status) => { this.summarize(status); }, openExtensions, profiles);
    const back = tab("‹ К замечанию", () => {
      this.select(true);
      back.hidden = true;
      this.diagnostics.querySelector<HTMLElement>(".diag-inspector h3")?.focus({ preventScroll: true });
    });
    back.hidden = true;
    top.append(back);
    this.tabs.forEach((item) => item.addEventListener("click", () => { back.hidden = true; }));
    this.diagnostics.addEventListener("aconsole:finding-code", (event) => {
      const { path, line } = (event as CustomEvent<{ path: string; line: number }>).detail;
      this.select(false);
      this.codeView.element.hidden = false;
      this.codeView.openFile(path, line);
      back.hidden = false;
      back.focus();
    });
    top.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !event.defaultPrevented && !back.hidden) back.click();
    });
    this.code.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !event.defaultPrevented && !back.hidden) back.click();
    });
    attachSegmentThumb(bar);
    this.select(false);
    this.unlink = link.connect((filter: DiagnosticsFilter) => {
      this.select(true);
      this.view.show(filter);
    });
  }

  dispose(): void {
    this.unlink();
    this.view.dispose();
    this.search.dispose();
  }

  private select(diagnostics: boolean): void {
    this.code.hidden = diagnostics;
    this.diagnostics.hidden = !diagnostics;
    this.tabs[0].setAttribute("aria-pressed", String(!diagnostics));
    this.tabs[1].setAttribute("aria-pressed", String(diagnostics));
    const switcher = diagnostics ? this.view.switcher : this.codeView.switcher;
    if (switcher.parentElement !== this.slot) this.slot.replaceChildren(switcher);
  }

  /**
   * The counter stays in sight on both sections: errors make it red with a
   * mark, warnings alone say «Требуют внимания». A failed analyzer or an
   * incomplete coverage is a separate mark beside it.
   */
  private summarize(status: ProjectStatus): void {
    const { errors, warnings, notes } = status.totals;
    const total = (errors ?? 0) + (warnings ?? 0) + (notes ?? 0);
    const coverage = describeCoverage(status);
    const mark = (level: string, sign: string, value: number, word: string): HTMLElement => {
      const node = this.count.ownerDocument.createElement("span");
      node.className = "index-mark";
      node.dataset.level = level;
      node.textContent = `${sign} ${value.toLocaleString("ru")}`;
      node.title = word;
      return node;
    };
    const marks: HTMLElement[] = [];
    if (errors) marks.push(mark("error", "⨯", errors, `Ошибок: ${errors}`));
    if (warnings) marks.push(mark("warning", "⚠", warnings, `Предупреждений: ${warnings}`));
    if (!total && (status.freshness.health !== "clean" || status.failed_checks)) {
      const unknown = mark("unknown", "—", 0, coverage);
      unknown.textContent = status.freshness.health === "no_checks" ? "Нет проверок" : "Нет данных";
      marks.push(unknown);
    }
    else if (!marks.length) marks.push(mark("clean", "✓", total, total ? `Заметок: ${total}` : "Замечаний нет"));
    this.count.replaceChildren(...marks);
    this.count.dataset.level = marks[0]?.dataset.level ?? "unknown";
    this.count.title = [errors ? `ошибок ${errors}` : "", warnings ? `предупреждений ${warnings}` : "",
      !errors && warnings ? "требуют внимания" : ""].filter(Boolean).join(", ");
    const broken = status.failed_checks > 0;
    // Only a short mark here; the words are in the status line of Diagnostics.
    this.health.textContent = broken ? " !" : status.freshness.health === "partial" ? " ◐" : "";
    this.health.title = broken ? `Сбой анализатора: ${status.failed_checks}` : coverage;
    this.health.dataset.state = broken ? "failed" : status.freshness.health;
    this.tabs[1].dataset.health = status.freshness.health;
    this.tabs[1].title = `Диагностика: ${total}. ${this.count.title} ${coverage}`.trim();
  }
}
