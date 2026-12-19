import { expect, test } from "@playwright/test";
import type { DialogSnapshot } from "../../src/views/agent_dialog_view";

test("agent progress follows the turn clock, tool output and waiting state", async ({ page }) => {
  const start = new Date("2026-12-19T12:00:00Z").getTime();
  await page.clock.install({ time: start - 5000 });
  await page.clock.pauseAt(start);
  await page.goto("/tests/e2e/harness.html");
  await page.addStyleTag({ url: "/src/ui/glass.css" });
  await page.evaluate(async () => {
    const path = "/src/views/agent_dialog_view.ts";
    const { AgentDialogView }: typeof import("../../src/views/agent_dialog_view") = await import(path);
    const host = document.querySelector<HTMLElement>("#app")!;
    let dialog: InstanceType<typeof AgentDialogView>;
    document.addEventListener("test-dialog", (event) => {
      const { snapshot, remount } = (event as CustomEvent).detail;
      if (remount) {
        dialog?.dispose();
        host.replaceChildren();
        dialog = new AgentDialogView(host, (command) => {
          host.dataset.lastCommand = JSON.stringify(command);
          return true;
        });
        dialog.element.hidden = false;
        dialog.setState(true, false);
      }
      dialog.render(snapshot);
    });
  });
  const render = async (snapshot: DialogSnapshot, remount = false): Promise<void> => {
    await page.evaluate((detail) => document.dispatchEvent(new CustomEvent("test-dialog", { detail })),
      { snapshot, remount });
  };

  const timer = page.getByRole("timer");
  const status = page.getByText("Агент работает", { exact: true });
  const ready = { ready: true, agent_kind: "codex", model: "gpt-test",
    modes: ["default", "plan"], efforts: { "gpt-test": ["medium", "high"] } };
  const busy = { ...ready, mode: "plan", effort: "high", busy: true, started_at_ms: start };
  await render(ready, true);
  const mode = page.getByRole("combobox", { name: "Режим", exact: true });
  const effort = page.getByRole("combobox", { name: "Рассуждения", exact: true });
  await mode.selectOption({ label: "Планирование" });
  await effort.selectOption("high");
  await page.getByRole("textbox", { name: "Сообщение агенту" }).fill("Test");
  await page.getByRole("button", { name: "Отправить" }).click();
  await expect(page.getByText("Отправляем сообщение", { exact: true })).toBeVisible();
  const sent = await page.locator("#app").getAttribute("data-last-command");
  expect(JSON.parse(sent ?? "{}")).toMatchObject({ type: "prompt", mode: "plan", effort: "high" });

  await render(busy);
  await expect(status).toBeVisible();
  await expect(timer).toHaveText("0:00");
  await expect(page.getByText("Пока без вывода")).toBeVisible();
  await expect(status.evaluate((el) => getComputedStyle(el, "::before").animationName)).resolves.toBe("glass-spin");
  await page.clock.runFor(3000);
  await expect(timer).toHaveText("0:03");

  const withTool: DialogSnapshot = {
    ...busy, last_output_at_ms: start + 3000,
    entries: [{ id: "tool-1", kind: "tool", name: "Bash", status: "running", text: "pwd", output: "" }],
  };
  await render(withTool);
  await page.clock.runFor(3000);
  await expect(page.getByRole("button", { name: /Bash.*pwd/ })).toBeVisible();
  await expect(timer).toHaveText("0:06");
  await expect(page.getByText("Последний вывод 0:03 назад")).toBeVisible();

  await render(withTool, true);
  await expect(timer).toHaveText("0:06");
  await expect(mode).toHaveValue("plan");
  await expect(effort).toHaveValue("high");
  await render({ ...withTool, pending: { request: { title: "Вопрос", approval: true, payload: {} } } });
  const waiting = page.getByText("Ждёт вашего ответа");
  await expect(waiting).toBeVisible();
  await expect(waiting.evaluate((el) => getComputedStyle(el, "::before").animationName)).resolves.toBe("none");
  await render({ ready: true, busy: false });
  await expect(timer).toBeHidden();
});
