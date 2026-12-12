import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApprovalQueue } from "../src/store/approval_queue";
import type { WsClientState } from "../src/transport/ws_client";

function row(id: string, session: string): Record<string, unknown> {
  return { id, session_id: session, summary: id, expires_ms: 1 };
}

class FakeClient {
  state: WsClientState = "open";
  requests: Record<string, unknown>[] = [];
  fail: string | null = null;
  reads = 0;
  gate: Promise<void> | null = null;
  notice: (method: string) => void = () => undefined;
  opened: (state: WsClientState) => void = () => undefined;

  onNotice = (listener: (method: string) => void): (() => void) => {
    this.notice = listener;
    return () => undefined;
  };

  onState = (listener: (state: WsClientState) => void): (() => void) => {
    this.opened = listener;
    return () => undefined;
  };

  request = async (method: string): Promise<unknown> => {
    if (method === "approval.answer") {
      if (this.fail !== null) throw new Error(this.fail);
      this.requests = this.requests.slice(1);
      return { ok: true };
    }
    this.reads += 1;
    const requests = this.requests;
    await this.gate;
    if (this.fail === "offline") throw new Error("offline");
    return { requests, coverage: [{ session_id: "a", agent: "claude", state: "active", detail: "" }] };
  };
}

function setup(): { client: FakeClient; queue: ApprovalQueue } {
  const client = new FakeClient();
  return { client, queue: new ApprovalQueue(client as never) };
}

const answer = { decision: "allow", remember: "", pattern: "" } as const;

describe("ApprovalQueue", () => {
  beforeEach(() => { vi.useFakeTimers(); });
  afterEach(() => { vi.useRealTimers(); });

  it("reads the list on connection and on its own notice only", async () => {
    const { client, queue } = setup();
    client.requests = [row("1", "a"), row("2", "a"), row("3", "b")];
    client.opened("open");
    await queue.refresh();
    expect([queue.waiting("a"), queue.waiting("b"), queue.waiting("c")]).toEqual([2, 1, 0]);
    expect(queue.coverage("a")?.state).toBe("active");
    const before = client.reads;
    client.notice("something.else");
    expect(client.reads).toBe(before);
    client.requests = [];
    client.notice("approval.changed");
    await vi.advanceTimersByTimeAsync(0);
    expect(queue.requests).toEqual([]);
  });

  it("reads again when a notice arrives during a read", async () => {
    const { client, queue } = setup();
    let open = (): void => undefined;
    client.gate = new Promise((resolve) => { open = resolve; });
    const first = queue.refresh();
    client.requests = [row("late", "a")];
    client.notice("approval.changed");
    open();
    await first;
    expect(queue.requests.map((item) => item.id)).toEqual(["late"]);
  });

  it("keeps the last list through a failed read and repeats it", async () => {
    const { client, queue } = setup();
    client.requests = [row("1", "a")];
    await queue.refresh();
    client.fail = "offline";
    await queue.refresh();
    expect(queue.waiting("a")).toBe(1);
    client.fail = null;
    client.requests = [];
    await vi.advanceTimersByTimeAsync(1000);
    expect(queue.waiting("a")).toBe(0);
  });

  it("reports why an answer failed and keeps the request", async () => {
    const { client, queue } = setup();
    client.requests = [row("1", "a")];
    await queue.refresh();
    client.fail = "Could not save the rule";
    await expect(queue.answer("1", answer)).rejects.toThrow("Could not save the rule");
    expect(queue.waiting("a")).toBe(1);
    client.fail = null;
    await queue.answer("1", answer);
    expect(queue.waiting("a")).toBe(0);
  });
});
