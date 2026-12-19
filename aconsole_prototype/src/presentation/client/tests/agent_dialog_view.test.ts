// @vitest-environment happy-dom
import { describe, expect, it } from "vitest";

import { AgentDialogView, type DialogEntry, type DialogSnapshot } from "../src/views/agent_dialog_view";

const entry = (id: string, kind: DialogEntry["kind"], text: string): DialogEntry =>
  ({ id, kind, text, name: "", status: "completed", output: "" });

function view(): { dialog: AgentDialogView; sent: Record<string, unknown>[] } {
  const sent: Record<string, unknown>[] = [];
  const dialog = new AgentDialogView(document.body, (command) => { sent.push(command); return true; });
  dialog.element.hidden = false;
  dialog.setState(true, false);
  return { dialog, sent };
}

describe("AgentDialogView", () => {
  it("keeps unchanged messages and replaces only the streamed one", () => {
    const { dialog } = view();
    const base: DialogSnapshot = { ready: true, entries: [entry("u", "user", "hi"), entry("a", "assistant", "par")] };
    dialog.render(base);
    const [user, answer] = Array.from(dialog.element.querySelectorAll("article"));
    dialog.render({ ...base, entries: [entry("u", "user", "hi"), entry("a", "assistant", "partial answer")] });
    const [userAfter, answerAfter] = Array.from(dialog.element.querySelectorAll("article"));
    expect(userAfter).toBe(user);
    expect(answerAfter).not.toBe(answer);
    expect(answerAfter?.textContent).toContain("partial answer");
    dialog.render({ ...base, entries: [entry("u", "user", "hi"), entry("a", "assistant", "partial answer")] });
    expect(dialog.element.querySelectorAll("article")[1]).toBe(answerAfter);
    dialog.dispose();
  });

  it("offers models from the catalog and the CLI in a list and sends the chosen one", () => {
    const { dialog, sent } = view();
    dialog.setModels(["opus", "sonnet"]);
    dialog.render({ ready: true, model: "sonnet", efforts: { "gpt-5": ["low"], "*": ["high"] }, entries: [] });
    const select = dialog.element.querySelector<HTMLSelectElement>("select[aria-label='Модель агента']");
    const values = Array.from(select?.options ?? []).map((option) => option.value);
    expect(values).toEqual(["", "opus", "gpt-5", "\u0000manual"]);
    select!.value = "opus";
    select!.dispatchEvent(new Event("change"));
    const input = dialog.element.querySelector("textarea")!;
    input.value = "go";
    dialog.element.querySelector("form")!.dispatchEvent(new Event("submit"));
    expect(sent[0]).toMatchObject({ type: "prompt", text: "go", model: "opus" });
    dialog.dispose();
  });
});
