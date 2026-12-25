import type { ProjectStatus } from "../contracts/project_state";
import type { WsClient } from "../transport/ws_client";

export const ANALYSIS_NOTICE = "analysis.changed";
/** A lost notice is made good by this slow reading. */
const FALLBACK_MS = 15_000;

/**
 * Keeps the project state of one session up to date.
 *
 * A notice only says "read again". One request runs at a time, and an answer
 * older than the shown one is dropped. Without a connection the last state
 * stays, and `online` tells the views to say how old it is.
 */
export class ProjectStateFollower {
  status: ProjectStatus | null = null;
  error: string | null = null;
  private readonly stops: readonly (() => void)[];
  private readonly timer: ReturnType<typeof setInterval>;
  private reading = false;
  private again = false;
  private disposed = false;

  constructor(
    private readonly client: WsClient,
    private readonly sessionId: string,
    private readonly changed: () => void,
  ) {
    this.stops = [
      client.onNotice((method) => { if (method === ANALYSIS_NOTICE) void this.refresh(); }),
      client.onState((state) => {
        if (this.disposed) return;
        if (state === "open") void this.refresh();
        else this.changed();
      }),
    ];
    this.timer = setInterval(() => { void this.refresh(); }, FALLBACK_MS);
    void this.refresh();
  }

  get online(): boolean { return this.client.state === "open"; }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    for (const stop of this.stops) stop();
  }

  /** Show an answer that another command has already brought. */
  accept(status: ProjectStatus): void {
    const shown = this.status;
    if (shown !== null && status.freshness.state_seq < shown.freshness.state_seq) return;
    this.status = status;
    this.error = null;
    this.changed();
  }

  async refresh(): Promise<void> {
    if (this.disposed || !this.online) return;
    if (this.reading) {
      this.again = true;
      return;
    }
    this.reading = true;
    try {
      do {
        this.again = false;
        const status = await this.client.request("analysis.status",
          { session_id: this.sessionId }) as ProjectStatus;
        if (!this.disposed) this.accept(status);
      } while (this.again && !this.disposed && this.online);
    } catch (error) {
      if (this.disposed) return;
      this.error = messageOf(error);
      this.changed();
    } finally {
      this.reading = false;
    }
  }
}

export function messageOf(error: unknown): string {
  if (error !== null && typeof error === "object" && "message" in error && error.message === "METHOD_NOT_FOUND") {
    return "Страница и демон AConsole разных версий. Обновите страницу (F5); если не поможет, перезапустите AConsole.";
  }
  const text = error !== null && typeof error === "object" && "message" in error
    ? String(error.message) : String(error);
  // The page comes from the disk at once, the daemon keeps the code it was started with.
  return text.includes("params do not match the method DTO") && text.includes("unknown field")
    ? "AConsole обновлена, но ещё работает прежняя версия. Перезапустите AConsole и повторите: введённый текст сохранится."
    : text;
}

/** The details of a refusal of the daemon: ``reason`` and the revisions of a conflict. */
export function detailsOf(error: unknown): Readonly<Record<string, unknown>> {
  const data = (error as { data?: { details?: unknown } } | null)?.data;
  const details = data?.details;
  return typeof details === "object" && details !== null ? details as Record<string, unknown> : {};
}

/** The one line that never calls unchecked files clean. */
export function describeCoverage(status: ProjectStatus): string {
  switch (status.freshness.health) {
    case "updating": return "Обновляется";
    case "no_checks": return "Нет включённых проверок";
    case "partial": return "Часть файлов не проверена";
    case "clean": return "Проверено, замечаний нет";
    default: return "Проверено";
  }
}

export function clock(ms: number | null): string {
  return ms === null ? "—" : new Date(ms).toLocaleTimeString("ru");
}

/** Opens Diagnostics from elsewhere, also before its panel exists. */
/** Where a link opens Diagnostics; ``batch:<id>`` opens one batch of fixes. */
export type DiagnosticsFilter = "all" | "session" | "failed" | "runs" | "fixes" | `batch:${string}`;

export class DiagnosticsLink {
  private wanted: DiagnosticsFilter | null = null;
  private listener: ((filter: DiagnosticsFilter) => void) | null = null;

  open(filter: DiagnosticsFilter): void {
    if (this.listener === null) this.wanted = filter;
    else this.listener(filter);
  }

  /** The panel takes the links over; a link that came before it is delivered at once. */
  connect(listener: (filter: DiagnosticsFilter) => void): () => void {
    this.listener = listener;
    const wanted = this.wanted;
    this.wanted = null;
    if (wanted !== null) listener(wanted);
    return () => { if (this.listener === listener) this.listener = null; };
  }
}
