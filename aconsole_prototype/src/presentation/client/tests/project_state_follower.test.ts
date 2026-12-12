import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { ProjectStatus } from "../src/contracts/project_state";
import { DiagnosticsLink, ProjectStateFollower, describeCoverage } from "../src/store/project_state_follower";
import type { WsClient } from "../src/transport/ws_client";

function status(seq: number, health = "clean"): ProjectStatus {
  return {
    freshness: { revision: seq, state_seq: seq, observed_at_ms: 1, health },
    coverage: { files: 1, parsed: 1, syntax_errors: 0, unread: 0 },
    checks: [], totals: {}, failed_checks: 0,
  };
}

class FakeClient {
  state = "open";
  readonly answers: ((value: ProjectStatus) => void)[] = [];
  private notice: (method: string) => void = () => {};
  private moved: (state: string) => void = () => {};
  onNotice(listener: (method: string) => void): () => void { this.notice = listener; return () => {}; }
  onState(listener: (state: string) => void): () => void { this.moved = listener; return () => {}; }
  request(): Promise<ProjectStatus> { return new Promise((done) => { this.answers.push(done); }); }
  tell(method = "analysis.changed"): void { this.notice(method); }
  move(state: string): void { this.state = state; this.moved(state); }
}

const settle = async (): Promise<void> => { for (let i = 0; i < 8; i += 1) await Promise.resolve(); };

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

test("notices during a reading make one more reading", async () => {
  const client = new FakeClient();
  const follower = new ProjectStateFollower(client as unknown as WsClient, "ses", () => {});
  client.tell(); client.tell(); client.tell("approval.changed"); client.tell();
  expect(client.answers).toHaveLength(1);
  client.answers[0]?.(status(1));
  await settle();
  expect(client.answers).toHaveLength(2);
  client.answers[1]?.(status(2));
  await settle();
  expect(client.answers).toHaveLength(2);
  expect(follower.status?.freshness.state_seq).toBe(2);
  follower.dispose();
});

test("a late answer never replaces a newer state", async () => {
  const client = new FakeClient();
  const follower = new ProjectStateFollower(client as unknown as WsClient, "ses", () => {});
  follower.accept(status(5));
  client.answers[0]?.(status(4, "findings"));
  await settle();
  expect(follower.status?.freshness.health).toBe("clean");
  follower.dispose();
});

test("a lost connection keeps the last state and a new one reads it again", async () => {
  const client = new FakeClient();
  const changed = vi.fn();
  const follower = new ProjectStateFollower(client as unknown as WsClient, "ses", changed);
  client.answers[0]?.(status(1));
  await settle();
  changed.mockClear();
  client.move("closed");
  expect(changed).toHaveBeenCalledOnce();
  expect([follower.online, follower.status?.freshness.state_seq]).toEqual([false, 1]);
  client.move("open");
  expect(client.answers).toHaveLength(2);
  follower.dispose();
});

test("only a checked project is called clean", () => {
  const texts = ["updating", "no_checks", "partial", "findings", "clean"].map((health) =>
    describeCoverage(status(1, health)));
  expect(texts).toEqual(["Обновляется", "Нет включённых проверок", "Часть файлов не проверена",
    "Проверено", "Проверено, замечаний нет"]);
});

test("a link opened before its panel exists is delivered to it once", () => {
  const link = new DiagnosticsLink();
  const seen: string[] = [];
  link.open("session");
  const stop = link.connect((filter) => { seen.push(filter); });
  link.open("failed");
  stop();
  link.open("all");
  expect(seen).toEqual(["session", "failed"]);
});
