import { readProjects, type ProjectEntry } from "../store/project_list";
import { WsClient } from "./ws_client";

const RETRY_MS = 1000;
/** Agents and tasks start and stop without a notice; the marks on the tabs follow them. */
const REFRESH_MS = 10_000;
/** A project may build a large database before it is ready. */
const REQUEST_MS = 120_000;

/** The page data of the daemon. */
export interface PageData {
  /** The WebSocket URL without a project. */
  readonly wsUrl: string;
  readonly projectId: string | null;
  readonly profiles: readonly string[];
  readonly agents: readonly { readonly name: string; readonly executable: string }[];
}

/**
 * The control connection: it needs no open project and tells what is open.
 *
 * Every attempt to connect reads the page data again, because a restarted
 * daemon has a new credential.
 */
export class ControlLink {
  page: PageData | null = null;
  projects: readonly ProjectEntry[] = [];
  ready = false;
  private client: WsClient | null = null;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private readonly timer: ReturnType<typeof setInterval>;
  private reading: Promise<void> | null = null;
  private again = false;
  private disposed = false;

  constructor(
    private readonly load: () => Promise<PageData>,
    private readonly changed: () => void,
  ) {
    this.timer = setInterval(() => {
      if (this.ready && !document.hidden) void this.refresh().catch(() => {});
    }, REFRESH_MS);
  }

  async connect(): Promise<void> {
    if (this.disposed) return;
    this.client?.dispose();
    this.client = null;
    try {
      this.page = await this.load();
      const url = `${this.page.wsUrl}?project_id=local`;
      const client = new WsClient(url, { requestTimeoutMs: REQUEST_MS });
      this.client = client;
      client.onNotice((method) => {
        if (method === "project.changed") void this.refresh().catch(() => {});
      });
      client.onState((state) => {
        if (client !== this.client) return;
        if (state === "open") {
          void this.refresh().then(() => {
            this.ready = true;
            this.changed();
          }).catch(() => {});
        } else if (state === "closed" || state === "error") this.lost();
      });
      client.connect();
    } catch (error) {
      this.lost();
      throw error;
    }
  }

  call(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
    if (this.client === null) return Promise.reject(new Error("Нет связи с AConsole"));
    return (this.client.request as (m: string, p: unknown) => Promise<unknown>)
      .call(this.client, method, params);
  }

  /** Read the list now; a change that arrives meanwhile is read right after. */
  refresh(): Promise<void> {
    this.again = true;
    this.reading ??= (async () => {
      try {
        while (this.again) {
          this.again = false;
          this.projects = readProjects(await this.call("project.list"));
        }
      } finally {
        this.reading = null;
      }
      this.changed();
    })();
    return this.reading;
  }

  dispose(): void {
    this.disposed = true;
    clearInterval(this.timer);
    if (this.retry !== null) clearTimeout(this.retry);
    this.client?.dispose();
  }

  private lost(): void {
    this.ready = false;
    this.changed();
    if (this.disposed || this.retry !== null) return;
    this.retry = setTimeout(() => {
      this.retry = null;
      void this.connect().catch(() => {});
    }, RETRY_MS);
  }
}
