import { describe, expect, it } from "vitest";
import { messageOf } from "../src/store/project_state_follower";

describe("messageOf", () => {
  it("asks for a restart when the daemon is older than the page", () => {
    const old = new Error("params do not match the method DTO: Object contains unknown field `continues`");
    expect(messageOf(old)).toContain("Перезапустите AConsole");
    expect(messageOf(new Error("Напишите вопрос."))).toBe("Напишите вопрос.");
  });
});
