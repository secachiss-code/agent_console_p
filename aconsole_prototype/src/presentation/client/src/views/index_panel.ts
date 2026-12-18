import type { ProjectStatus } from "../contracts/project_state";
import {
  describeCoverage, type DiagnosticsFilter, type DiagnosticsLink,
} from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";
import { DiagnosticsView, type OpenExtensions } from "./diagnostics_view";

/** The Index panel: code search and the diagnostics of the same files. */
export class IndexPanel {
  private readonly code: HTMLElement;
  private readonly diagnostics: HTMLElement;
  private readonly tabs: readonly [HTMLButtonElement, HTMLButtonElement];
  private readonly search: { dispose(): void };
  private readonly view: DiagnosticsView;
  private readonly unlink: () => void;

  constructor(
    host: HTMLElement, client: WsClient, sessionId: string, link: DiagnosticsLink,
    openExtensions: OpenExtensions, createSearch: (host: HTMLElement) => { dispose(): void },
    profiles: readonly string[] = [],
  ) {
    const doc = host.ownerDocument;
    const bar = doc.createElement("div");
    bar.className = "index-tabs";
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Index");
    const tab = (title: string, act: () => void): HTMLButtonElement => {
      const button = doc.createElement("button");
      button.type = "button";
      button.textContent = title;
      button.addEventListener("click", act);
      return button;
    };
    this.tabs = [tab("Код", () => { this.select(false); }),
      tab("Диагностика", () => { this.select(true); })];
    this.tabs[1].dataset.tab = "diagnostics";
    bar.append(...this.tabs);
    this.code = doc.createElement("div");
    this.diagnostics = doc.createElement("div");
    this.diagnostics.className = "diagnostics";
    host.append(bar, this.code, this.diagnostics);
    this.search = createSearch(this.code);
    this.view = new DiagnosticsView(this.diagnostics, client, sessionId,
      (status) => { this.summarize(status); }, openExtensions, profiles);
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
  }

  private summarize(status: ProjectStatus): void {
    const { errors, warnings, notes } = status.totals;
    const total = (errors ?? 0) + (warnings ?? 0) + (notes ?? 0);
    const coverage = describeCoverage(status);
    this.tabs[1].textContent = `Диагностика · ${total} · ${coverage}`;
    this.tabs[1].dataset.health = status.freshness.health;
  }
}
