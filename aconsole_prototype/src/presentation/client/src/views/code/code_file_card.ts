import type { WsClient } from "../../transport/ws_client";
import { messageOf } from "../../store/project_state_follower";
import { button, el, meter } from "../diagnostics/dom";
import {
  type FileDetail, type FunctionDetail, number, readCode, ROLE_TITLES, SOURCE_TITLES, option,
} from "./code_types";

const PART_TITLES: Readonly<Record<string, readonly [string, string, string]>> = {
  condition: ["условие", "условия", "условий"], loop: ["цикл", "цикла", "циклов"],
  case: ["вариант выбора", "варианта выбора", "вариантов выбора"],
  except: ["обработчик исключений", "обработчика исключений", "обработчиков исключений"],
  ternary: ["тернарное выражение", "тернарных выражения", "тернарных выражений"],
  boolean: ["логический переход", "логических перехода", "логических переходов"],
};
const SOURCE_LIMIT = 4000;

/** Complexity bands; the limits can be set by a person later, the defaults are 1–10, 11–20, 21+. */
export const BANDS = { calm: 10, high: 20 } as const;

export function band(complexity: number): "calm" | "high" | "critical" {
  return complexity > BANDS.high ? "critical" : complexity > BANDS.calm ? "high" : "calm";
}

function plural(count: number, forms: readonly [string, string, string]): string {
  const ten = count % 10;
  const hundred = count % 100;
  const form = ten === 1 && hundred !== 11 ? forms[0]
    : ten >= 2 && ten <= 4 && (hundred < 12 || hundred > 14) ? forms[1] : forms[2];
  return `${count} ${form}`;
}

/** «17 = 1 базовый путь + 10 условий + 4 цикла + 2 логических перехода». */
export function explain(fn: FunctionDetail): string {
  const parts = new Map<string, number>();
  for (const [kind] of fn.points) parts.set(kind, (parts.get(kind) ?? 0) + 1);
  const words = [...parts].map(([kind, count]) => plural(count, PART_TITLES[kind] ?? [kind, kind, kind]));
  return [`${fn.complexity} = 1 базовый путь`, ...words].join(" + ");
}

/**
 * One file: language and role with their reasons, the complexity of each
 * function, the branch points of the chosen one, and the indexed source.
 */
export class CodeFileCard {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private detail: FileDetail | null = null;
  private request = 0;
  path = "";
  chosen = "";

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly back: () => void, private readonly roleChanged: () => void,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "code-file");
    this.element.setAttribute("aria-label", "Файл");
  }

  async open(path: string, line?: number): Promise<void> {
    const request = ++this.request;
    if (path !== this.path) this.chosen = "";
    this.path = path;
    try {
      const detail = await readCode<FileDetail | null>(this.client, this.sessionId, { view: "file", path });
      if (request !== this.request) return;
      this.detail = detail;
      this.draw(line);
    } catch (error) {
      if (request === this.request) this.element.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
    }
  }

  private draw(line?: number): void {
    const doc = this.doc;
    const detail = this.detail;
    const backButton = button(doc, "← К карте", this.back, "code-back");
    if (detail === null) {
      this.element.replaceChildren(backButton, el(doc, "p", "diag-empty", "Файла нет в индексе."));
      return;
    }
    const head = el(doc, "header", "code-file-head");
    head.append(el(doc, "h3", "code-file-path", detail.path), el(doc, "p", "diag-muted",
      `${detail.language || "язык не определён"} · ${ROLE_TITLES[detail.role] ?? detail.role} · ` +
      `${number(detail.lines)} строк${detail.inline_tests ? ` · встроенных тестов ${detail.inline_tests}` : ""}`));
    this.element.replaceChildren(backButton, head, this.reasons(detail), this.functions(detail),
      this.source(detail, line));
  }

  private reasons(detail: FileDetail): HTMLElement {
    const doc = this.doc;
    const box = el(doc, "details", "code-reasons");
    const why = (source: string, value: string) =>
      `${SOURCE_TITLES[source] ?? source}${value ? ` (${value})` : ""}`;
    box.append(el(doc, "summary", "", "Почему так определено"),
      el(doc, "p", "diag-muted", `Язык — ${why(detail.language_source, detail.language_detail)}.`),
      el(doc, "p", "diag-muted", `Назначение — ${why(detail.role_source, detail.role_detail)}.`));
    const label = el(doc, "label", "code-role-override", "Назначение для проекта ");
    const select = el(doc, "select");
    select.append(option(doc, "Автоматически", ""));
    for (const [role, title] of Object.entries(ROLE_TITLES)) select.append(option(doc, title, role));
    const own = detail.overrides.find((item) => item.pattern === detail.path);
    select.value = own?.role ?? "";
    select.addEventListener("change", () => { void this.setRole(select.value); });
    label.append(select);
    box.append(label);
    if (detail.overrides.some((item) => item.pattern !== detail.path)) {
      box.append(el(doc, "p", "diag-muted", `Действует правило каталога: ${detail.overrides
        .filter((item) => item.pattern !== detail.path).map((item) => item.pattern).join(", ")}`));
    }
    return box;
  }

  private async setRole(role: string): Promise<void> {
    try {
      await readCode(this.client, this.sessionId, { view: "role", path: this.path, role });
      this.roleChanged();
      await this.open(this.path);
    } catch (error) {
      this.element.append(el(this.doc, "p", "diag-reason", messageOf(error)));
    }
  }

  private functions(detail: FileDetail): HTMLElement {
    const doc = this.doc;
    const box = el(doc, "section", "code-functions");
    box.append(el(doc, "h4", "", "Сложность функций"));
    if (detail.metrics === "unsupported") {
      box.append(el(doc, "p", "diag-muted", "Для этого языка сложность не считается."));
      return box;
    }
    if (detail.metrics === "syntax_error") {
      box.append(el(doc, "p", "diag-warning", "Файл не разобран: ошибка синтаксиса. Показан прежний расчёт."));
    }
    if (!detail.functions.length) {
      box.append(el(doc, "p", "diag-muted", "Функций нет."));
      return box;
    }
    const sorted = [...detail.functions].sort((a, b) => b.complexity - a.complexity);
    const max = sorted[0]?.complexity ?? 1;
    const list = el(doc, "ol", "code-bars");
    for (const fn of sorted.slice(0, 40)) {
      const row = el(doc, "li", "code-bar");
      const key = `${fn.qualname}:${fn.line_start}`;
      const pick = button(doc, "", () => {
        this.chosen = this.chosen === key ? "" : key;
        this.draw(fn.line_start);
      }, "code-bar-button");
      pick.setAttribute("aria-expanded", String(this.chosen === key));
      pick.dataset.band = band(fn.complexity);
      pick.append(el(doc, "span", "code-bar-name", fn.qualname), meter(doc, fn.complexity, max, band(fn.complexity)),
        el(doc, "span", "diag-num", String(fn.complexity)));
      if (fn.test) pick.append(el(doc, "span", "diag-muted", "тест"));
      row.append(pick);
      if (this.chosen === key) row.append(this.breakdown(fn));
      list.append(row);
    }
    box.append(list);
    if (sorted.length > 40) box.append(el(doc, "p", "diag-muted", `Ещё функций: ${sorted.length - 40}`));
    return box;
  }

  private breakdown(fn: FunctionDetail): HTMLElement {
    const doc = this.doc;
    const box = el(doc, "div", "code-breakdown");
    box.append(el(doc, "p", "", explain(fn)));
    const points = el(doc, "ul", "code-points");
    for (const [kind, line] of fn.points.slice(0, 12)) {
      const item = el(doc, "li");
      item.append(button(doc, `строка ${line} · ${PART_TITLES[kind]?.[0] ?? kind}`,
        () => { this.goto(line); }, "diag-link"));
      points.append(item);
    }
    if (fn.points.length > 12) points.append(el(doc, "li", "diag-muted", `ещё ${fn.points.length - 12}`));
    box.append(points, button(doc, `Открыть ${fn.name}, строка ${fn.line_start}`,
      () => { this.goto(fn.line_start); }, "diag-link"));
    return box;
  }

  private source(detail: FileDetail, line?: number): HTMLElement {
    const doc = this.doc;
    const box = el(doc, "section", "code-source");
    box.append(el(doc, "h4", "", "Исходник"));
    if (!detail.text && detail.lines > 0) {
      box.append(el(doc, "p", "diag-muted", "Текст не хранится: это файл данных больше 64 КБ."));
      return box;
    }
    const lines = detail.text.split("\n");
    const pre = el(doc, "pre", "code-lines");
    pre.tabIndex = 0;
    pre.setAttribute("aria-label", `Исходник ${detail.path}`);
    for (const [index, text] of lines.slice(0, SOURCE_LIMIT).entries()) {
      const row = el(doc, "span", "code-line");
      row.dataset.line = String(index + 1);
      if (index + 1 === line) row.dataset.current = "true";
      row.append(el(doc, "span", "code-line-no", String(index + 1)), doc.createTextNode(`${text}\n`));
      pre.append(row);
    }
    box.append(pre);
    if (lines.length > SOURCE_LIMIT) box.append(el(doc, "p", "diag-muted", `Показаны первые ${number(SOURCE_LIMIT)} строк.`));
    if (line !== undefined) queueMicrotask(() => { this.scrollTo(line); });
    return box;
  }

  private goto(line: number): void {
    this.element.querySelectorAll<HTMLElement>(".code-line[data-current]").forEach((row) => { delete row.dataset.current; });
    const row = this.element.querySelector<HTMLElement>(`.code-line[data-line="${line}"]`);
    if (row) row.dataset.current = "true";
    this.scrollTo(line);
  }

  /** Only the source scrolls: the card and the map stay where they are. */
  private scrollTo(line: number): void {
    const pre = this.element.querySelector<HTMLElement>(".code-lines");
    const row = pre?.querySelector<HTMLElement>(`.code-line[data-line="${line}"]`);
    if (!pre || !row) return;
    pre.scrollTop = Math.max(0, row.offsetTop - pre.offsetTop - pre.clientHeight / 2);
  }
}
