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
    // The CLI's catalog only: the effort table also names hidden models.
    expect(values).toEqual(["", "opus", "\u0000manual"]);
    select!.value = "opus";
    select!.dispatchEvent(new Event("change"));
    const input = dialog.element.querySelector("textarea")!;
    input.value = "go";
    dialog.element.querySelector("form")!.dispatchEvent(new Event("submit"));
    expect(sent[0]).toMatchObject({ type: "prompt", text: "go", model: "opus" });
    dialog.dispose();
  });

  it("falls back to the effort table without a catalog", () => {
    const { dialog } = view();
    dialog.render({ ready: true, model: "a", efforts: { a: ["low"], b: ["high"] }, entries: [] });
    const select = dialog.element.querySelector<HTMLSelectElement>("select[aria-label='Модель агента']");
    expect(Array.from(select?.options ?? []).map((option) => option.value)).toEqual(["", "b", "\u0000manual"]);
    dialog.dispose();
  });

  it("returns to the current model after an alias was applied under its full name", () => {
    const { dialog, sent } = view();
    dialog.setModels(["haiku", "opus"]);
    dialog.render({ ready: true, model: "claude-opus-5-5", entries: [] });
    const select = dialog.element.querySelector<HTMLSelectElement>("select[aria-label='Модель агента']")!;
    select.value = "haiku";
    select.dispatchEvent(new Event("change"));
    const input = dialog.element.querySelector("textarea")!;
    input.value = "go";
    dialog.element.querySelector("form")!.dispatchEvent(new Event("submit"));
    const id = String(sent[0]?.id);
    dialog.render({ ready: true, model: "claude-haiku-5-5", entries: [entry(id, "user", "go"), entry("r", "assistant", "ok")] });
    expect(select.value).toBe("");
    expect(select.options[0]?.textContent).toContain("claude-haiku-5-5");
    dialog.dispose();
  });

  it("keeps a refused model and gives the message back to the field", () => {
    const { dialog, sent } = view();
    dialog.setModels(["haiku"]);
    dialog.render({ ready: true, model: "claude-opus-5-5", entries: [] });
    const select = dialog.element.querySelector<HTMLSelectElement>("select[aria-label='Модель агента']")!;
    select.value = "haiku";
    select.dispatchEvent(new Event("change"));
    const input = dialog.element.querySelector("textarea")!;
    input.value = "important text";
    dialog.element.querySelector("form")!.dispatchEvent(new Event("submit"));
    expect(input.value).toBe("");
    const id = String(sent[0]?.id);
    dialog.render({ ready: true, model: "claude-opus-5-5", error: "Model 'haiku' not found", entries: [entry(id, "user", "important text")] });
    expect(input.value).toBe("important text");
    expect(select.value).toBe("haiku");
    dialog.dispose();
  });

  it("renders a heading followed directly by text", () => {
    const { dialog } = view();
    dialog.render({ ready: true, entries: [entry("a", "assistant", "## Title\nBody **bold**\n\n| a | b |\n|---|---|\n| 1 | 2 |")] });
    const article = dialog.element.querySelector("article")!;
    expect(article.querySelector("h4")?.textContent).toBe("Title");
    expect(article.querySelector("p")?.textContent).toBe("Body bold");
    expect(article.querySelectorAll("td")).toHaveLength(2);
    dialog.dispose();
  });
});

it("keeps a draft and a pending decision through appearance changes, then updates a revised command", async () => {
  const { watchUiPrefs, applyUiPrefs, setUiPrefs } = await import("../src/store/ui_prefs");
  const { dialog, sent } = view();
  const stop = watchUiPrefs((prefs) => applyUiPrefs(document.documentElement, prefs));
  const command = "echo " + "Ж".repeat(2500);
  const pending = { title: "item/commandExecution/requestApproval", payload: { command }, approval: true };
  dialog.render({ ready: true, entries: [], pending: { one: pending } });
  const draft = dialog.element.querySelector("form textarea")!;
  draft.value = "Черновик";
  draft.focus();
  draft.setSelectionRange(1, 4);
  const box = dialog.element.querySelector(".agent-dialog-request")!;
  for (let i = 0; i < 20; i++) setUiPrefs({ glass: i % 2 ? "full" : "reduced", theme: "ads" });
  expect(box.isConnected).toBe(true);
  expect(box.textContent).toContain(command);
  expect(document.activeElement).toBe(draft);
  expect([draft.value, draft.selectionStart, draft.selectionEnd]).toEqual(["Черновик", 1, 4]);
  box.querySelector<HTMLButtonElement>("button")!.focus();
  dialog.render({ ready: true, entries: [], pending: { one: { ...pending, payload: { command: "echo updated" } } } });
  expect(dialog.element.querySelector(".agent-dialog-request")?.textContent).toContain("echo updated");
  expect(document.activeElement?.textContent).toBe("Отклонить");
  expect(sent).toHaveLength(0);
  stop();
  dialog.dispose();
});
