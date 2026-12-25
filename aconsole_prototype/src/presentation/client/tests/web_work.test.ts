// @vitest-environment happy-dom
import { expect, it } from "vitest";
import { accepts, bytesOf } from "../companion/attach";
import { siteMessage } from "../companion/messages";
import { callList, sentLine, withoutCalls } from "../src/views/web_message_parts";

it("shows an answer without the calls that are listed below it", () => {
  const answer = "Читаю.\n\n```aconsole\n{\"tool\": \"file_read\", \"path\": \"a.py\"}\n```\n\n{\"tool\": \"project_status\"}\n\n```json\n{\"name\": 1}\n```";
  expect(withoutCalls(answer)).toBe("Читаю.\n\n```json\n{\"name\": 1}\n```");
  const list = callList(document, [
    { call_id: "1", answer_id: "a", tool: "file_read", args: "{\"path\": \"фото.png\"}", state: "done", file: "фото.png" },
    { call_id: "2", answer_id: "a", tool: "file_read", args: "{\"path\": \".env\"}", state: "failed", note: "секрет" },
  ]);
  expect(Array.from(list.children, (item) => item.textContent)).toEqual([
    "Прочитан файл · фото.png · передан файлом", "Не выполнено: file_read · .env · секрет"]);
});

it("says what the sent text consists of", () => {
  expect(sentLine({ question: 5 })).toBe("≈ 5 ток.");
  expect(sentLine({ question: 5, history: 20, skills: 0 })).toBe("≈ 25 ток.: вопрос 5 · переписка 20");
  expect(sentLine({})).toBe("");
});

it("gives a file only to a field that takes its type, byte for byte", () => {
  const photo = { name: "Фото.PNG", type: "image/png" };
  expect([accepts("", photo), accepts("image/*", photo), accepts(".png,.jpg", photo), accepts(".pdf", photo)])
    .toEqual([true, true, true, false]);
  expect([...bytesOf(btoa("\x00\xff\x89"))]).toEqual([0, 255, 137]);
  expect(siteMessage({ kind: "file", attempt: "a", file: "f", offset: 0 })).not.toBeNull();
  expect(siteMessage({ kind: "file", attempt: "a", file: "f", offset: "0" })).toBeNull();
});
