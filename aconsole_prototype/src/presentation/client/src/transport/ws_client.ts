import { liveRpcMethods, type LiveRpcMethod } from "../contracts/catalog";

type JsonValue =
  | null | boolean | number | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };

type RpcParams = Readonly<Record<string, JsonValue>>;

export class WsClient {
  private socket: WebSocket | null = null;

  private nextRequestId = 1;

  constructor(private readonly url: string) {}

  connect(): void {
    this.socket = new WebSocket(this.url);
  }

  request(method: LiveRpcMethod, params: RpcParams = {}): number | null {
    const socket = this.socket;
    if (socket === null || socket.readyState !== WebSocket.OPEN) {
      return null;
    }
    const id = this.nextRequestId;
    if (!Number.isSafeInteger(id)) {
      throw new RangeError("RPC request ids exhausted");
    }
    socket.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
    this.nextRequestId = id + 1;
    return id;
  }
}

export function knownMethods(): readonly LiveRpcMethod[] {
  return liveRpcMethods;
}
