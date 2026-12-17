import { describe, expect, it } from "vitest";

import { PendingAsks, pendingAsks } from "../src/store/pending_asks";
import { WsClientError } from "../src/transport/ws_client";

describe("PendingAsks (D1)", () => {
  it("resends a lost question with the same request and parameters", async () => {
    const asks = new PendingAsks();
    const sent: Record<string, unknown>[] = [];
    await expect(asks.send("k", { text: "q" }, async (params) => {
      sent.push(params);
      throw new WsClientError("RPC request 1 timed out");
    })).rejects.toThrow("timed out");
    const result = await asks.send("k", { text: "q" }, async (params) => {
      sent.push(params);
      return "queued";
    });
    expect(result).toBe("queued");
    expect(sent).toHaveLength(2);
    expect(sent[1]).toEqual(sent[0]);
    expect(typeof sent[0]?.request_id).toBe("string");
  });

  it("ignores the same action while the question is on its way", async () => {
    const asks = new PendingAsks();
    let release: (value: string) => void = () => {};
    const first = asks.send("k", { text: "q" }, () => new Promise<string>((done) => { release = done; }));
    expect(asks.running("k")).toBe(true);
    expect(await asks.send("k", { text: "q" }, async () => "twice")).toBeNull();
    release("once");
    expect(await first).toBe("once");
    expect(asks.running("k")).toBe(false);
  });

  it("ends the attempt on a daemon reply, so the next one is a new question", async () => {
    const asks = new PendingAsks();
    const ids: unknown[] = [];
    await expect(asks.send("k", { text: "q" }, async (params) => {
      ids.push(params.request_id);
      throw { code: -32602, message: "refused" };
    })).rejects.toMatchObject({ code: -32602 });
    await asks.send("k", { text: "q" }, async (params) => { ids.push(params.request_id); });
    await asks.send("other", { text: "new text" }, async (params) => { ids.push(params.request_id); });
    expect(new Set(ids).size).toBe(3);
  });

  it("is shared by every panel of one client and not across clients", () => {
    const one = {};
    expect(pendingAsks(one)).toBe(pendingAsks(one));
    expect(pendingAsks(one)).not.toBe(pendingAsks({}));
  });
});
