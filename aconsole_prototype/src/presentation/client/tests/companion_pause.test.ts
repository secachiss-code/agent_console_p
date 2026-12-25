import { describe, expect, it } from "vitest";
import { SEND_PAUSE_MS, sendPause } from "../companion/pause";

describe("the pause before a question is sent", () => {
  it("lies between nothing and twenty seconds", () => {
    expect(SEND_PAUSE_MS).toBe(20_000);
    expect(sendPause(undefined, () => 0)).toBe(0);
    expect(sendPause(undefined, () => 0.5)).toBe(10_000);
    expect(sendPause(undefined, () => 0.99999)).toBeLessThanOrEqual(20_000);
  });
});
