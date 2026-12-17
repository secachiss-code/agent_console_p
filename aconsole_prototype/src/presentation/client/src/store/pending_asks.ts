import { WsClientError } from "../transport/ws_client";

type JsonValue = string | number | boolean | null | readonly JsonValue[] |
  { readonly [key: string]: JsonValue };
export type AskParams = Readonly<Record<string, JsonValue>>;

interface Attempt {
  readonly params: AskParams;
  running: boolean;
}

/**
 * The questions of one client application that the daemon has not answered yet.
 *
 * A question whose answer was lost (a timeout, a broken connection) is sent
 * again with the same ``request_id`` and the same parameters, so the daemon
 * queues it once. While a question is on its way, the same action again does
 * nothing. A reply of the daemon, a result or an error, ends the attempt; a
 * different text is a new question. The registry belongs to the ``WsClient``
 * of the application: it outlives panel switches and reconnects, not a reload.
 */
export class PendingAsks {
  private readonly attempts = new Map<string, Attempt>();

  /**
   * Send ``params`` under ``key``, or resend the lost attempt with the same key.
   * ``null`` means the same question is still on its way and nothing was sent.
   */
  async send<T>(
    key: string, params: AskParams, request: (params: AskParams) => Promise<T>,
  ): Promise<T | null> {
    let attempt = this.attempts.get(key);
    if (attempt?.running === true) return null;
    if (attempt === undefined) {
      attempt = { params: { ...params, request_id: crypto.randomUUID() }, running: false };
      this.attempts.set(key, attempt);
    }
    attempt.running = true;
    try {
      const result = await request(attempt.params);
      this.attempts.delete(key);
      return result;
    } catch (error) {
      if (lost(error)) attempt.running = false;
      else this.attempts.delete(key);
      throw error;
    }
  }

  /** Whether a question under ``key`` is on its way now. */
  running(key: string): boolean {
    return this.attempts.get(key)?.running === true;
  }
}

/** The daemon may have taken the request: only the answer did not come back. */
function lost(error: unknown): boolean {
  return error instanceof WsClientError;
}

const registries = new WeakMap<object, PendingAsks>();

/** The registry of the application that owns ``client``. */
export function pendingAsks(client: object): PendingAsks {
  let found = registries.get(client);
  if (found === undefined) {
    found = new PendingAsks();
    registries.set(client, found);
  }
  return found;
}
