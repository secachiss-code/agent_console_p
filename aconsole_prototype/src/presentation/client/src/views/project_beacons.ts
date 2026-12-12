import {
  clock, ProjectStateFollower, type DiagnosticsFilter,
} from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";

const ANNOUNCE_MS = 1500;

/**
 * Beacons of the project state beside the agent status of one session.
 *
 * They do not depend on the CLI: a stopped agent changes nothing. Several
 * changes in a row make one message for a screen reader, and the focus never
 * moves by itself.
 */
export class ProjectBeacons {
  readonly element: HTMLElement;
  private readonly problems: HTMLButtonElement;
  private readonly failures: HTMLButtonElement;
  private readonly note: HTMLElement;
  private readonly live: HTMLElement;
  private readonly follower: ProjectStateFollower;
  private announced = "";
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    doc: Document, client: WsClient, sessionId: string,
    open: (filter: DiagnosticsFilter) => void,
  ) {
    this.element = doc.createElement("span");
    this.element.className = "project-beacons";
    const button = (filter: DiagnosticsFilter): HTMLButtonElement => {
      const node = doc.createElement("button");
      node.type = "button";
      node.className = "project-beacon";
      node.hidden = true;
      node.addEventListener("click", () => { open(filter); });
      return node;
    };
    this.problems = button("session");
    this.problems.dataset.beacon = "problems";
    this.failures = button("failed");
    this.failures.dataset.beacon = "failures";
    this.failures.dataset.level = "failure";
    this.note = doc.createElement("span");
    this.note.className = "project-beacon-note";
    this.live = doc.createElement("span");
    this.live.className = "sr-only";
    this.live.setAttribute("aria-live", "polite");
    this.element.append(this.problems, this.failures, this.note, this.live);
    this.follower = new ProjectStateFollower(client, sessionId, () => { this.render(); });
  }

  dispose(): void {
    if (this.timer !== null) clearTimeout(this.timer);
    this.follower.dispose();
  }

  private render(): void {
    const { status, online } = this.follower;
    if (status === null) return;
    const session = status.session ?? null;
    const appeared = session?.appeared ?? 0;
    const level = (session?.errors ?? 0) > 0 ? "error"
      : (session?.warnings ?? 0) > 0 ? "warning" : "info";
    const seen = online ? "" : ` Состояние на ${clock(status.freshness.observed_at_ms)}.`;
    this.problems.hidden = appeared === 0;
    this.problems.dataset.level = level;
    this.problems.textContent = `${level === "error" ? "⛔" : level === "warning" ? "⚠" : "ℹ"} ` +
      `Проблемы · ${appeared}`;
    this.problems.title = "Появилось или усилилось во время сессии: " +
      `ошибок ${session?.errors ?? 0}, предупреждений ${session?.warnings ?? 0}.${seen}`;
    this.problems.setAttribute("aria-label",
      `Проблемы, появившиеся во время сессии: ${appeared}. Открыть диагностику.${seen}`);
    const failed = status.failed_checks;
    this.failures.hidden = failed === 0;
    this.failures.textContent = `✖ Сбой проверки · ${failed}`;
    this.failures.title = `Анализатор не смог проверить файлы.${seen}`;
    this.failures.setAttribute("aria-label", `Сбой проверки: ${failed}. Открыть список запусков.${seen}`);
    const waiting = status.freshness.health === "updating";
    this.note.textContent = !online
      ? `Нет связи · состояние на ${clock(status.freshness.observed_at_ms)}`
      : waiting ? "Проверка обновляется"
        : (session?.without_base ?? 0) > 0 ? "Нет базы сравнения" : "";
    if (!waiting) this.announce(appeared, failed);
  }

  private announce(appeared: number, failed: number): void {
    const text = [appeared ? `Проблемы во время сессии: ${appeared}.` : "",
      failed ? `Сбой проверки: ${failed}.` : ""].filter(Boolean).join(" ");
    if (text === this.announced) return;
    this.announced = text;
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = setTimeout(() => { this.live.textContent = text; }, ANNOUNCE_MS);
  }
}
