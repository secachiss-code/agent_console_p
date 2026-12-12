import type { WsClient } from "../transport/ws_client";

/** One CLI request that waits for a person (``approval.pending``). */
export interface ApprovalRequest {
  readonly id: string;
  readonly agent: string;
  readonly session_id: string;
  readonly tool: string;
  readonly kind: string;
  readonly summary: string;
  readonly reason: string;
  readonly level: string | null;
  readonly suggestion: string;
  /** The CLI will ask in its own terminal when AConsole steps back. */
  readonly native: boolean;
  readonly created_ms: number;
  readonly expires_ms: number;
}

/** Whether AConsole sees the permission requests of one session's CLI. */
export interface ApprovalCoverage {
  readonly session_id: string;
  readonly agent: string;
  readonly state: string;
  readonly detail: string;
}

export interface ApprovalAnswer {
  readonly decision: "allow" | "deny" | "native";
  readonly remember: string;
  readonly pattern: string;
}

type QueueClient = Pick<WsClient, "request" | "onState" | "onNotice" | "state">;

const RETRY_MS = 1000;

function isRequest(raw: unknown): raw is ApprovalRequest {
  if (typeof raw !== "object" || raw === null) return false;
  const value = raw as Record<string, unknown>;
  return typeof value["id"] === "string" && typeof value["session_id"] === "string" &&
    typeof value["summary"] === "string" && typeof value["expires_ms"] === "number";
}

function isCoverage(raw: unknown): raw is ApprovalCoverage {
  if (typeof raw !== "object" || raw === null) return false;
  const value = raw as Record<string, unknown>;
  return typeof value["session_id"] === "string" && typeof value["state"] === "string";
}

/**
 * The requests that wait for a person: one model for the panel and the session rows.
 *
 * The server's list is the truth. It is read again after ``approval.changed``,
 * after every (re)connection and after an answer; a failed read is repeated.
 */
export class ApprovalQueue {
  private requestsValue: readonly ApprovalRequest[] = [];
  private coverageValue: ReadonlyMap<string, ApprovalCoverage> = new Map();
  private readonly listeners = new Set<() => void>();
  private readonly stops: readonly (() => void)[];
  private reading: Promise<void> | null = null;
  private stale = false;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private disposed = false;

  constructor(private readonly client: QueueClient) {
    this.stops = [
      client.onState((state) => { if (state === "open") void this.refresh(); }),
      client.onNotice((method) => { if (method === "approval.changed") void this.refresh(); }),
    ];
  }

  /** Oldest first. */
  get requests(): readonly ApprovalRequest[] {
    return this.requestsValue;
  }

  waiting(sessionId: string): number {
    return this.requestsValue.filter((request) => request.session_id === sessionId).length;
  }

  coverage(sessionId: string): ApprovalCoverage | undefined {
    return this.coverageValue.get(sessionId);
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  /** Send the answer, then read the list again. Rejects with the server's reason. */
  async answer(id: string, answer: ApprovalAnswer): Promise<void> {
    try {
      await this.client.request("approval.answer", { approval_id: id, ...answer });
    } finally {
      await this.refresh();
    }
  }

  /** Resolves once a list requested after this call has been read (or failed). */
  refresh(): Promise<void> {
    this.stale = true;
    this.reading ??= this.readAll().finally(() => {
      this.reading = null;
      if (this.stale && !this.disposed && this.client.state === "open") void this.refresh();
    });
    return this.reading;
  }

  dispose(): void {
    this.disposed = true;
    if (this.retry !== null) clearTimeout(this.retry);
    for (const stop of this.stops) stop();
    this.listeners.clear();
  }

  private async readAll(): Promise<void> {
    while (this.stale && !this.disposed && this.client.state === "open") {
      this.stale = false;
      try {
        const raw = await this.client.request("approval.pending", {}) as Record<string, unknown>;
        const { requests, coverage } = raw;
        if (!Array.isArray(requests) || !Array.isArray(coverage)) throw new Error("Invalid list");
        if (this.disposed) return;
        this.requestsValue = requests.filter(isRequest);
        this.coverageValue = new Map(coverage.filter(isCoverage).map((row) => [row.session_id, row]));
        for (const listener of [...this.listeners]) listener();
      } catch {
        this.retryLater();
        return;
      }
    }
  }

  private retryLater(): void {
    if (this.disposed || this.retry !== null) return;
    this.retry = setTimeout(() => { this.retry = null; void this.refresh(); }, RETRY_MS);
  }
}
