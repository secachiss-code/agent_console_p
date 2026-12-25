import type { WebCallView, WebFileView, WebSent } from "../contracts/web_work";

/** The text that the daemon keeps as the question of a turn that only carries results. */
export const RESULTS = "Результаты инструментов AConsole";

const NAMES: Readonly<Record<string, string>> = {
  file_read: "Прочитан файл", project_tree: "Список файлов", code_search: "Поиск по коду",
  project_status: "Состояние проекта", project_findings: "Замечания проверок",
  history_read: "Прежние сообщения", skill_read: "Скилл",
};
const PARTS: readonly (readonly [keyof WebSent, string])[] = [
  ["question", "вопрос"], ["history", "переписка"], ["skills", "скиллы"], ["tools", "инструменты"],
  ["results", "результаты"],
];
const BLOCK = /^[ \t]*(```|~~~)[^\n`]*\n\s*\{\s*"tool"[\s\S]*?\}\s*\n[ \t]*\1[ \t]*$/gm;
const LINE = /^[ \t]*\{\s*"tool"\s*:.*\}[ \t]*$/gm;

/** An answer without the calls that are listed below it. */
export function withoutCalls(text: string): string {
  return text.replace(BLOCK, "").replace(LINE, "").replace(/\n{3,}/g, "\n\n").trim();
}

export function estimated(tokens: number): string {
  return `≈ ${tokens.toLocaleString("ru")} ток.`;
}

/** What the text made for the site consists of; one part needs no list. */
export function sentLine(sent: WebSent): string {
  const parts = PARTS.map(([key, name]) => [name, sent[key] ?? 0] as const).filter(([, count]) => count > 0);
  const total = parts.reduce((sum, [, count]) => sum + count, 0);
  if (total === 0) return "";
  const list = parts.map(([name, count]) => `${name} ${count.toLocaleString("ru")}`).join(" · ");
  return parts.length > 1 ? `${estimated(total)}: ${list}` : estimated(total);
}

export function sizeOf(bytes: number): string {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} КБ`
    : `${(bytes / 1024 / 1024).toLocaleString("ru", { maximumFractionDigits: 1 })} МБ`;
}

export function fileChips(doc: Document, files: readonly WebFileView[]): HTMLElement {
  const list = doc.createElement("ul");
  list.className = "web-files";
  list.append(...files.map((file) => {
    const item = doc.createElement("li");
    item.textContent = `${file.name} · ${sizeOf(file.size)}`;
    return item;
  }));
  return list;
}

/** What the model asked for in one answer and whether it got it. */
export function callList(doc: Document, calls: readonly WebCallView[]): HTMLElement {
  const list = doc.createElement("ul");
  list.className = "web-calls";
  list.append(...calls.map((call) => {
    const item = doc.createElement("li");
    item.dataset.state = call.state;
    const subject = subjectOf(call.args);
    const name = call.state === "failed" ? `Не выполнено: ${call.tool}` : NAMES[call.tool] ?? call.tool;
    item.textContent = [name, subject, call.file ? "передан файлом" : "", call.note ?? ""].filter(Boolean).join(" · ");
    return item;
  }));
  return list;
}

function subjectOf(args: string): string {
  try {
    const values = Object.values(JSON.parse(args) as Record<string, unknown>);
    return values.filter((value) => typeof value === "string" || typeof value === "number").join(", ").slice(0, 200);
  } catch {
    return "";
  }
}
