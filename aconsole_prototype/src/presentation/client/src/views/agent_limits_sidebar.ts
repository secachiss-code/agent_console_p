import type { RunningCliLimits } from "../contracts/cli_limits";
import type { WsClient } from "../transport/ws_client";

const statusText = {
  waiting: "Waiting for limits…",
  unavailable: "Limits unavailable for this account",
  unsupported: "This CLI has no limits feed in AConsole",
};

export class AgentLimitsSidebar {
  private readonly content: HTMLElement;
  private readonly timer: ReturnType<typeof setInterval>;
  private readonly unsubscribe: () => void;
  private pending = false;
  private disposed = false;
  private rendered = "";

  constructor(
    host: HTMLElement,
    private readonly client: WsClient,
    private readonly sessionTitle: (id: string) => string | undefined,
  ) {
    const doc = host.ownerDocument;
    const heading = doc.createElement("h2");
    heading.textContent = "CLI limits";
    this.content = doc.createElement("div");
    this.content.className = "agent-limits-content";
    host.setAttribute("aria-label", "CLI limits");
    host.append(heading, this.content);
    this.message("Connecting…");
    this.unsubscribe = client.onState((state) => {
      if (state === "open") void this.refresh();
      else this.message("Connecting…");
    });
    this.timer = setInterval(() => { void this.refresh(); }, 2500);
    void this.refresh();
  }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    this.unsubscribe();
  }

  private async refresh(): Promise<void> {
    if (this.pending || this.disposed || this.client.state !== "open") return;
    this.pending = true;
    try {
      const rows = await this.client.request("pty.runningLimits", {}) as readonly RunningCliLimits[];
      if (this.disposed || this.client.state !== "open") return;
      if (rows.length === 0) {
        this.message("No running CLI agents");
        return;
      }
      const titles = rows.map((row) => this.sessionTitle(row.session_id));
      const key = JSON.stringify([rows, titles]);
      if (key === this.rendered) return;
      this.rendered = key;
      this.content.replaceChildren(...rows.map((row, i) => this.renderAgent(row, titles[i])));
    } catch {
      if (!this.disposed && this.client.state === "open") this.message("Could not load CLI limits");
    } finally {
      this.pending = false;
    }
  }

  private message(text: string): void {
    if (this.rendered === text) return;
    this.rendered = text;
    const state = this.content.ownerDocument.createElement("p");
    state.className = "agent-limit-note";
    state.textContent = text;
    this.content.replaceChildren(state);
  }

  private renderAgent(row: RunningCliLimits, title: string | undefined): HTMLElement {
    const doc = this.content.ownerDocument;
    const agent = doc.createElement("div");
    agent.className = "agent-limit";
    const name = doc.createElement("strong");
    name.textContent = row.profile_id;
    agent.append(name);
    if (title) {
      const session = doc.createElement("span");
      session.className = "agent-limit-session";
      session.textContent = title;
      agent.append(session);
    }
    if (row.status !== "ready") {
      const note = doc.createElement("p");
      note.className = "agent-limit-note";
      note.textContent = statusText[row.status];
      agent.append(note);
    }
    for (const window of row.windows) {
      const item = doc.createElement("div");
      item.className = "agent-limit-window";
      const label = doc.createElement("span");
      const value = doc.createElement("span");
      const left = Math.round((100 - window.used_percent) * 10) / 10;
      label.textContent = window.label;
      value.textContent = `${left}% left`;
      const meter = doc.createElement("progress");
      meter.max = 100;
      meter.value = left;
      meter.dataset.severity = left <= 10 ? "critical" : left <= 25 ? "warning" : "normal";
      meter.setAttribute("aria-label", `${row.profile_id} ${window.label} limit remaining`);
      item.append(label, value, meter);
      if (window.resets_at !== null) {
        const date = new Date(window.resets_at * 1000);
        const reset = doc.createElement("time");
        if (Number.isFinite(date.getTime())) {
          reset.dateTime = date.toISOString();
          reset.textContent = `Resets ${date.toLocaleString(undefined, {
            month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
          })}`;
          item.append(reset);
        }
      }
      agent.append(item);
    }
    return agent;
  }
}
