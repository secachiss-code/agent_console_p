import { SessionStore, type SessionRecord } from "./store/session_store";
import {
  WsClient,
  type WsClientOptions,
  type WsClientState,
} from "./transport/ws_client";
import { ShellView } from "./views/shell_view";

/** The visible state of the browser's connection to the E0 daemon. */
export type ClientConnectionState = "connecting" | "ready" | "error" | "disposed";

/**
 * The bootstrap document issued by E0.
 *
 * The local listener has no fixed route configuration, so both camelCase and
 * snake_case spellings are accepted. `endpoint`, `transport`, and `auth` may
 * wrap the URL and token, matching the shape returned by the Python runtime.
 */
export interface ClientBootstrap {
  readonly wsUrl?: string;
  readonly ws_url?: string;
  readonly websocketUrl?: string;
  readonly websocket_url?: string;
  readonly url?: string;
  readonly baseUrl?: string;
  readonly base_url?: string;
  readonly token?: string;
  readonly accessToken?: string;
  readonly access_token?: string;
  readonly projectId?: string;
  readonly project_id?: string;
  readonly project?: string | Readonly<Record<string, unknown>>;
  readonly endpoint?: string | Readonly<Record<string, unknown>>;
  readonly transport?: Readonly<Record<string, unknown>>;
  readonly auth?: Readonly<Record<string, unknown>>;
  readonly session?: Readonly<Record<string, unknown>>;
  readonly principal?: Readonly<Record<string, unknown>>;
  readonly autoReconnect?: boolean;
  readonly auto_reconnect?: boolean;
  readonly reconnectDelayMs?: number;
  readonly reconnect_delay_ms?: number;
  readonly requestTimeoutMs?: number;
  readonly request_timeout_ms?: number;
  readonly helloTimeoutMs?: number;
  readonly hello_timeout_ms?: number;
  /** Optional pre-created store; the entrypoint creates one when omitted. */
  readonly store?: SessionStore;
  readonly [key: string]: unknown;
}

/** The handle returned once the first snapshot pass has settled. */
export interface ClientHandle {
  readonly application: ClientApplication;
  readonly root: HTMLElement;
  readonly store: SessionStore;
  readonly client: WsClient;
  readonly shell: ShellView;
  readonly state: ClientConnectionState;
  readonly connectionState: ClientConnectionState;
  readonly error: string | null;
  connectAndLoadSnapshot(): Promise<void>;
  reconnect(): Promise<void>;
  dispose(): void;
}

interface NormalizedBootstrap {
  readonly url: string;
  readonly projectId: string;
  readonly token: string | null;
  readonly autoReconnect: boolean;
  readonly reconnectDelayMs: number;
  readonly requestTimeoutMs: number | undefined;
  readonly helloTimeoutMs: number | undefined;
}

const CONNECTION_LABELS: Readonly<Record<ClientConnectionState, string>> = {
  connecting: "Connecting",
  ready: "Ready",
  error: "Error",
  disposed: "Disposed",
};

const DEFAULT_RECONNECT_DELAY_MS = 500;

/**
 * The browser application behind the B08 entrypoint.
 *
 * It owns one store, one transport, one shell, and one small connection view.
 * A snapshot is requested through W05 (`catchUp`), which also recovers the
 * current cursor after reconnect and ignores work from an older socket
 * generation. Rendering only reads confirmed store rows.
 */
export class ClientApplication {
  private readonly view: ClientView;

  private readonly storeValue: SessionStore;

  private readonly clientValue: WsClient;

  private readonly shellValue: ShellView;

  private readonly projectId: string;

  private readonly autoReconnect: boolean;

  private readonly reconnectDelayMs: number;

  private readonly unsubscribeStore: () => void;

  private readonly unsubscribeClient: () => void;

  private stateValue: ClientConnectionState = "connecting";

  private errorValue: string | null = null;

  private disposed = false;

  private everReady = false;

  private loadGeneration = 0;

  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly root: HTMLElement,
    bootstrap: ClientBootstrap,
  ) {
    const normalized = normalizeBootstrap(bootstrap);
    this.projectId = normalized.projectId;
    this.autoReconnect = normalized.autoReconnect;
    this.reconnectDelayMs = normalized.reconnectDelayMs;

    this.storeValue =
      bootstrap.store instanceof SessionStore
        ? bootstrap.store
        : new SessionStore();
    this.view = new ClientView(root);
    this.shellValue = new ShellView(this.view.shellHost, {
      store: this.storeValue,
    });

    const clientOptions: WsClientOptions = {
      store: this.storeValue,
      requestTimeoutMs: normalized.requestTimeoutMs,
      helloTimeoutMs: normalized.helloTimeoutMs,
    };
    this.clientValue = new WsClient(normalized.url, clientOptions);

    this.unsubscribeStore = this.storeValue.subscribe((): void => {
      this.renderSessions();
    });
    this.unsubscribeClient = this.clientValue.onState(
      (state: WsClientState): void => {
        this.handleTransportState(state);
      },
    );
    this.view.setSelectHandler((projectId, sessionId): void => {
      this.openWorkspace(projectId, sessionId);
    });
    this.stateValue = "connecting";
    this.view.setConnection("connecting", null);
    this.renderSessions();
  }

  get rootElement(): HTMLElement {
    return this.root;
  }

  get store(): SessionStore {
    return this.storeValue;
  }

  get client(): WsClient {
    return this.clientValue;
  }

  get shell(): ShellView {
    return this.shellValue;
  }

  get state(): ClientConnectionState {
    return this.stateValue;
  }

  get connectionState(): ClientConnectionState {
    return this.stateValue;
  }

  get error(): string | null {
    return this.errorValue;
  }

  /** Load the first accepted snapshot for the bootstrap project. */
  async connectAndLoadSnapshot(): Promise<void> {
    await this.load(true);
  }

  /** Reconnect and let W05 restore the cursor or take a fresh snapshot. */
  async reconnect(): Promise<void> {
    if (this.disposed) {
      return;
    }
    this.cancelReconnect();
    await this.load(false);
  }

  /** Release every subscription, the shell, and the socket. */
  dispose(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.loadGeneration += 1;
    this.cancelReconnect();
    this.unsubscribeStore();
    this.unsubscribeClient();
    this.shellValue.dispose();
    this.clientValue.dispose();
    this.view.dispose();
    this.stateValue = "disposed";
    this.errorValue = null;
  }

  private async load(initial: boolean): Promise<void> {
    if (this.disposed) {
      return;
    }
    const generation = ++this.loadGeneration;
    this.errorValue = null;
    this.setConnection("connecting", null);
    try {
      if (this.storeValue.activeProjectId !== this.projectId) {
        this.storeValue.selectProject(this.projectId);
      }
      this.clientValue.connect();
      const cursor = initial ? null : this.storeValue.cursor(this.projectId);
      await this.clientValue.catchUp(this.projectId, cursor);
      if (this.isStale(generation)) {
        return;
      }
      this.everReady = true;
      this.setConnection("ready", null);
    } catch (error) {
      if (this.isStale(generation)) {
        return;
      }
      this.setConnection("error", messageOf(error));
    }
  }

  private handleTransportState(state: WsClientState): void {
    if (this.disposed) {
      return;
    }
    if (state === "open") {
      if (this.stateValue !== "ready") {
        this.setConnection("connecting", null);
      }
      return;
    }
    if (state !== "closed" && state !== "error") {
      return;
    }
    if (!this.everReady) {
      return;
    }
    const message = state === "error" ? "WebSocket error" : "Connection lost";
    this.setConnection("error", message);
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (!this.autoReconnect || this.disposed || this.reconnectTimer !== null) {
      return;
    }
    this.reconnectTimer = setTimeout((): void => {
      this.reconnectTimer = null;
      if (!this.disposed) {
        void this.reconnect();
      }
    }, this.reconnectDelayMs);
  }

  private cancelReconnect(): void {
    if (this.reconnectTimer === null) {
      return;
    }
    clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
  }

  private isStale(generation: number): boolean {
    return this.disposed || generation !== this.loadGeneration;
  }

  private setConnection(
    state: ClientConnectionState,
    error: string | null,
  ): void {
    this.stateValue = state;
    this.errorValue = error;
    this.view.setConnection(state, error);
    this.renderSessions();
  }

  private renderSessions(): void {
    if (this.disposed) {
      return;
    }
    const scope = this.storeValue.activeProjectId ?? this.projectId;
    const rows = this.storeValue.list(scope);
    const active =
      scope === this.projectId ? this.storeValue.activeSessionId : null;
    this.view.renderSessions(rows, active);
  }

  private openWorkspace(projectId: string, sessionId: string): void {
    if (this.disposed) {
      return;
    }
    try {
      this.shellValue.showWorkspace({ projectId, sessionId });
    } catch (error) {
      this.setConnection("error", messageOf(error));
    }
  }
}

/**
 * Mount the client on an existing element and finish the first snapshot pass.
 *
 * Connection failures are rendered in the returned handle instead of
 * rejecting, so an empty store still presents the confirmed error state.
 */
export async function startClient(
  root: HTMLElement,
  bootstrap: ClientBootstrap,
): Promise<ClientHandle> {
  const application = new ClientApplication(root, bootstrap);
  await application.connectAndLoadSnapshot();
  return createHandle(application);
}

/** Legacy entrypoint kept for callers that only need the shell text mount. */
export function boot(
  root: HTMLElement,
  bootstrap: ClientBootstrap | null = windowBootstrap(),
): void {
  if (bootstrap === null) {
    const shell = new ShellView(root);
    shell.mount("aconsole");
    return;
  }
  void startClient(root, bootstrap).catch((error: unknown): void => {
    root.textContent = `AConsole could not start: ${messageOf(error)}`;
  });
}

class ClientView {
  private readonly status: HTMLElement;

  private readonly detail: HTMLElement;

  private readonly list: HTMLElement;

  readonly shellHost: HTMLElement;

  private readonly documentValue: Document;

  private selectHandler:
    | ((projectId: string, sessionId: string) => void)
    | null = null;

  constructor(private readonly root: HTMLElement) {
    const owner = root.ownerDocument;
    if (owner === null && typeof document === "undefined") {
      throw new Error("startClient requires a DOM document");
    }
    this.documentValue = owner ?? document;
    root.replaceChildren();

    const container = this.createElement("div");
    container.className = "client";
    container.dataset.view = "client";

    this.status = this.createElement("div");
    this.status.className = "client-connection";
    this.status.dataset.role = "connection";
    this.status.dataset.state = "connecting";
    this.status.setAttribute("role", "status");
    this.status.setAttribute("aria-live", "polite");

    this.detail = this.createElement("div");
    this.detail.className = "client-connection-detail";
    this.detail.dataset.role = "connection-detail";
    this.detail.hidden = true;

    const sidebar = this.createElement("aside");
    sidebar.className = "client-sidebar";
    sidebar.dataset.role = "sidebar";
    sidebar.setAttribute("aria-label", "Sessions");

    const heading = this.createElement("h2");
    heading.textContent = "Sessions";

    this.list = this.createElement("ul");
    this.list.className = "client-session-list";
    this.list.dataset.role = "session-list";

    sidebar.append(heading, this.list);

    this.shellHost = this.createElement("div");
    this.shellHost.className = "client-shell";
    this.shellHost.dataset.role = "shell-host";

    container.append(this.status, this.detail, sidebar, this.shellHost);
    root.append(container);
  }

  setSelectHandler(
    handler: (projectId: string, sessionId: string) => void,
  ): void {
    this.selectHandler = handler;
  }

  setConnection(state: ClientConnectionState, error: string | null): void {
    this.status.dataset.state = state;
    this.status.textContent = `Connection: ${CONNECTION_LABELS[state]}`;
    this.detail.textContent = error ?? "";
    this.detail.hidden = error === null;
    if (error !== null) {
      this.detail.dataset.state = state;
    } else {
      delete this.detail.dataset.state;
    }
  }

  renderSessions(
    rows: readonly SessionRecord[],
    activeSessionId: string | null,
  ): void {
    const items: HTMLElement[] = [];
    for (const row of rows) {
      const item = this.createElement("li");
      item.className = "client-session";
      item.dataset.sessionId = row.sessionId;
      item.dataset.projectId = row.projectId;
      if (row.sessionId === activeSessionId) {
        item.dataset.active = "true";
      }

      const button = this.createElement("button");
      button.type = "button";
      button.className = "client-session-button";
      button.dataset.role = "session";
      button.dataset.sessionId = row.sessionId;
      button.dataset.projectId = row.projectId;
      button.dataset.status = row.status;
      button.textContent = row.title;
      button.setAttribute(
        "aria-current",
        row.sessionId === activeSessionId ? "true" : "false",
      );
      button.addEventListener("click", (): void => {
        this.selectHandler?.(row.projectId, row.sessionId);
      });

      item.append(button);
      items.push(item);
    }
    if (items.length === 0) {
      const empty = this.createElement("li");
      empty.className = "client-empty";
      empty.textContent = "No sessions";
      items.push(empty);
    }
    this.list.replaceChildren(...items);
  }

  dispose(): void {
    this.selectHandler = null;
    this.root.replaceChildren();
  }

  private createElement<K extends keyof HTMLElementTagNameMap>(
    tag: K,
  ): HTMLElementTagNameMap[K] {
    return this.documentValue.createElement(tag);
  }
}

function createHandle(application: ClientApplication): ClientHandle {
  return {
    application,
    root: application.rootElement,
    store: application.store,
    client: application.client,
    shell: application.shell,
    get state(): ClientConnectionState {
      return application.state;
    },
    get connectionState(): ClientConnectionState {
      return application.connectionState;
    },
    get error(): string | null {
      return application.error;
    },
    connectAndLoadSnapshot: (): Promise<void> =>
      application.connectAndLoadSnapshot(),
    reconnect: (): Promise<void> => application.reconnect(),
    dispose: (): void => application.dispose(),
  };
}

function normalizeBootstrap(bootstrap: ClientBootstrap): NormalizedBootstrap {
  const root = asRecord(bootstrap);
  if (root === null) {
    throw new TypeError("ClientBootstrap must be an object");
  }
  const endpoint = asRecord(root["endpoint"]);
  const transport = asRecord(root["transport"]);
  const auth = asRecord(root["auth"]);
  const session = asRecord(root["session"]);
  const principal = asRecord(root["principal"]);
  const project = asRecord(root["project"]);
  const sources = [
    root,
    endpoint,
    transport,
    auth,
    session,
    principal,
    project,
    asRecord(root["bootstrap"]),
  ];

  const directUrl = firstText(sources, [
    "wsUrl",
    "ws_url",
    "websocketUrl",
    "websocket_url",
    "url",
  ]);
  const endpointText =
    typeof root["endpoint"] === "string" ? root["endpoint"] : null;
  const baseUrl = firstText(sources, ["baseUrl", "base_url"]);
  const rawUrl =
    directUrl ??
    endpointText ??
    (baseUrl === null ? null : websocketUrlFromBase(baseUrl));
  if (rawUrl === null) {
    throw new TypeError("ClientBootstrap requires a WebSocket URL");
  }
  const url = normalizeWebSocketUrl(rawUrl);

  const token =
    firstText(sources, [
      "token",
      "accessToken",
      "access_token",
      "bearer",
    ]) ?? null;
  const projectText =
    typeof root["project"] === "string" ? root["project"] : null;
  const projectId =
    firstText(sources, ["projectId", "project_id", "project"]) ??
    projectText ??
    queryParameter(url, "project_id") ??
    queryParameter(url, "projectId");
  if (projectId === null || projectId.length === 0) {
    throw new TypeError("ClientBootstrap requires a project id");
  }

  return {
    url: withContext(url, token, projectId),
    projectId,
    token,
    autoReconnect:
      readBoolean(root, ["autoReconnect", "auto_reconnect"]) ?? true,
    reconnectDelayMs:
      readNumber(root, ["reconnectDelayMs", "reconnect_delay_ms"]) ??
      DEFAULT_RECONNECT_DELAY_MS,
    requestTimeoutMs: readPositiveNumber(root, [
      "requestTimeoutMs",
      "request_timeout_ms",
    ]),
    helloTimeoutMs: readPositiveNumber(root, [
      "helloTimeoutMs",
      "hello_timeout_ms",
    ]),
  };
}

function normalizeWebSocketUrl(value: string): string {
  const trimmed = value.trim();
  if (trimmed.length === 0) {
    throw new TypeError("WebSocket URL must not be empty");
  }
  if (/^https:\/\//i.test(trimmed)) {
    return `wss://${trimmed.slice("https://".length)}`;
  }
  if (/^http:\/\//i.test(trimmed)) {
    return `ws://${trimmed.slice("http://".length)}`;
  }
  if (/^wss?:\/\//i.test(trimmed)) {
    return trimmed;
  }
  throw new TypeError(`unsupported WebSocket URL: ${trimmed}`);
}

function websocketUrlFromBase(base: string): string {
  const trimmed = base.replace(/\/+$/, "");
  return trimmed.endsWith("/ws") ? trimmed : `${trimmed}/ws`;
}

function withContext(
  url: string,
  token: string | null,
  projectId: string,
): string {
  let next = url;
  if (token !== null && token.length > 0 && !hasQueryParameter(next, "token")) {
    next = appendQuery(next, "token", token);
  }
  if (
    !hasQueryParameter(next, "project_id") &&
    !hasQueryParameter(next, "projectId")
  ) {
    next = appendQuery(next, "project_id", projectId);
  }
  return next;
}

function appendQuery(url: string, name: string, value: string): string {
  const hash = url.indexOf("#");
  const head = hash === -1 ? url : url.slice(0, hash);
  const tail = hash === -1 ? "" : url.slice(hash);
  const separator = head.includes("?") ? "&" : "?";
  return `${head}${separator}${encodeURIComponent(name)}=${encodeURIComponent(value)}${tail}`;
}

function hasQueryParameter(url: string, name: string): boolean {
  return queryParameter(url, name) !== null;
}

function queryParameter(url: string, name: string): string | null {
  const start = url.indexOf("?");
  if (start === -1) {
    return null;
  }
  const hash = url.indexOf("#", start);
  const query = url.slice(start + 1, hash === -1 ? undefined : hash);
  for (const pair of query.split("&")) {
    if (pair.length === 0) {
      continue;
    }
    const separator = pair.indexOf("=");
    const rawName = separator === -1 ? pair : pair.slice(0, separator);
    let decoded: string;
    try {
      decoded = decodeURIComponent(rawName);
    } catch {
      continue;
    }
    if (decoded === name) {
      return separator === -1 ? "" : pair.slice(separator + 1);
    }
  }
  return null;
}

function firstText(
  sources: readonly (Readonly<Record<string, unknown>> | null)[],
  names: readonly string[],
): string | null {
  for (const source of sources) {
    const value = readText(source, names);
    if (value !== null && value.length > 0) {
      return value;
    }
  }
  return null;
}

function readText(
  source: Readonly<Record<string, unknown>> | null,
  names: readonly string[],
): string | null {
  if (source === null) {
    return null;
  }
  for (const name of names) {
    const value = source[name];
    if (typeof value === "string" && value.length > 0) {
      return value;
    }
  }
  return null;
}

function readNumber(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): number | null {
  for (const name of names) {
    const value = source[name];
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
      return value;
    }
  }
  return null;
}

function readPositiveNumber(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): number | undefined {
  const value = readNumber(source, names);
  return value === null || value <= 0 ? undefined : value;
}

function readBoolean(
  source: Readonly<Record<string, unknown>>,
  names: readonly string[],
): boolean | null {
  for (const name of names) {
    const value = source[name];
    if (typeof value === "boolean") {
      return value;
    }
  }
  return null;
}

function messageOf(error: unknown): string {
  if (error instanceof Error && error.message.length > 0) {
    return error.message;
  }
  if (typeof error === "string" && error.length > 0) {
    return error;
  }
  const record = asRecord(error);
  if (record === null) {
    return "Connection failed";
  }
  const direct = readText(record, ["message", "reason", "code"]);
  if (direct !== null) {
    return direct;
  }
  const data = asRecord(record["data"]);
  const nested = data === null ? null : readText(data, ["message", "reason"]);
  if (nested !== null) {
    return nested;
  }
  const nestedError = asRecord(record["error"]);
  const nestedMessage =
    nestedError === null ? null : readText(nestedError, ["message", "reason"]);
  return nestedMessage ?? "Connection failed";
}

function asRecord(
  value: unknown,
): Readonly<Record<string, unknown>> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function windowBootstrap(): ClientBootstrap | null {
  if (typeof window === "undefined") {
    return null;
  }
  const candidate = (window as unknown as Record<string, unknown>)[
    "__ACONSOLE_BOOTSTRAP__"
  ];
  return asRecord(candidate) as ClientBootstrap | null;
}

const app =
  typeof document === "undefined" ||
  typeof document.querySelector !== "function"
    ? null
    : document.querySelector("#app");
if (app !== null) {
  boot(app as HTMLElement);
}
