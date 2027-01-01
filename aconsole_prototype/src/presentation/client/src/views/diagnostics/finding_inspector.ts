import type { Snippet } from "../../contracts/finding_group";
import type { CheckStatus, FindingItem } from "../../contracts/project_state";
import type { DiagnosticsStore } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import type { OpenExtensions } from "../diagnostics_view";
import { button, el } from "./dom";
import { MARKS, ruleTitle, SEVERITY } from "./labels";

/** Fix one finding: the inspector hands the finding to the fix dialog. */
export type FixOne = (item: FindingItem) => void;

/**
 * The details of one finding: what it is, where, the analyzer's own words, the
 * code around it when the file is still the checked one, and what to do next.
 */
export class FindingInspector {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private request = 0;
  private checks: readonly CheckStatus[] = [];
  private fixable = new Set<string>();

  constructor(
    doc: Document, private readonly client: WsClient, private readonly store: DiagnosticsStore,
    private readonly fix: FixOne, private readonly openExtensions: OpenExtensions,
  ) {
    this.doc = doc;
    this.element = el(doc, "aside", "diag-inspector");
    this.element.setAttribute("aria-label", "Замечание");
    this.element.hidden = true;
  }

  setChecks(checks: readonly CheckStatus[]): void {
    this.checks = checks;
    this.fixable = new Set(checks.filter((check) => check.fixes)
      .map((check) => `${check.extension_id}/${check.check_id}`));
  }

  show(item: FindingItem | null): void {
    const request = ++this.request;
    this.element.hidden = item === null;
    if (item === null) {
      this.element.replaceChildren();
      return;
    }
    const doc = this.doc;
    const check = this.checks.find((one) => one.extension_id === item.extension_id
      && one.check_id === item.check_id);
    const back = button(doc, "‹ К списку", () => { this.store.select(null); }, "diag-back");
    const head = el(doc, "header", "diag-inspector-head");
    head.dataset.severity = item.severity;
    const title = el(doc, "h3", "", ruleTitle(item.rule, item.message));
    title.tabIndex = -1;
    head.append(back, title, el(doc, "p", "diag-inspector-meta",
      `${SEVERITY[item.severity] ?? item.severity} · ${check?.title ?? `${item.extension_id}/${item.check_id}`} · ${item.rule}`));
    const place = el(doc, "div", "diag-place-row");
    const address = `${item.path}:${item.line}:${item.column}`;
    const copy = button(doc, "Копировать адрес", () => {
      void doc.defaultView?.navigator.clipboard?.writeText(address).then(
        () => { copy.textContent = "Скопировано"; }, () => { copy.textContent = "Не удалось"; });
    }, "diag-small");
    place.append(el(doc, "code", "diag-place", `${item.path} · строка ${item.line}, столбец ${item.column}`), copy);
    if (item.path && item.line > 0) {
      place.append(button(doc, "Открыть код", () => {
        this.element.dispatchEvent(new CustomEvent("aconsole:finding-code", {
          bubbles: true, detail: { path: item.path, line: item.line },
        }));
      }, "diag-small"));
    } else {
      place.replaceChildren(el(doc, "span", "diag-muted", "Анализатор не указал положение в файле."));
    }
    const message = el(doc, "section", "diag-message-full");
    message.append(el(doc, "h4", "", "Сообщение анализатора"), el(doc, "pre", "diag-original", item.message));
    if (item.truncated) message.append(el(doc, "p", "diag-muted", "Сообщение сокращено в отчёте."));
    const mark = MARKS[item.since_start ?? ""];
    const status = el(doc, "p", "diag-muted", mark ? `Сравнение с началом сессии: ${mark.toLowerCase()}.` : "");
    const code = el(doc, "section", "diag-snippet");
    code.append(el(doc, "h4", "", "Код"), el(doc, "p", "diag-loading", "Загрузка фрагмента…"));
    const actions = el(doc, "div", "diag-inspector-actions");
    const fix = button(doc, "Исправить…", () => { this.fix(item); }, "diag-primary");
    fix.setAttribute("aria-label", `Исправить замечание ${item.rule} в ${item.path}:${item.line}`);
    actions.append(fix,
      button(doc, "Все замечания файла", () => { this.store.setFilters({ path: item.path }, true); }),
      button(doc, "Все по правилу", () => {
        this.store.setFilters({ extension: item.extension_id, check_id: item.check_id, rule: item.rule }, true);
      }),
      button(doc, "Настройки анализатора", () => { this.openExtensions(item.extension_id); }));
    const auto = el(doc, "p", "diag-muted", this.fixable.has(`${item.extension_id}/${item.check_id}`)
      ? "Эта проверка умеет исправлять сама; подходит ли правка этому правилу, выяснится при попытке."
      : "Эта проверка не исправляет сама: исправление делает агент.");
    this.element.replaceChildren(head, place, message, status, code, actions, auto);
    title.focus({ preventScroll: true });
    if (item.path && item.line > 0) void this.snippet(item, code, request);
    else code.hidden = true;
  }

  private async snippet(item: FindingItem, host: HTMLElement, request: number): Promise<void> {
    let answer: Snippet;
    try {
      answer = await this.client.request("analysis.snippet", { path: item.path, line: item.line }) as Snippet;
    } catch (error) {
      if (request === this.request) host.replaceChildren(el(this.doc, "h4", "", "Код"), el(this.doc, "p", "diag-empty", messageOf(error)));
      return;
    }
    if (request !== this.request) return;
    const doc = this.doc;
    const parts: HTMLElement[] = [el(doc, "h4", "", "Код")];
    if (answer.state !== "ok") {
      const why = el(doc, "p", "diag-warning", answer.reason ?? "Фрагмент недоступен");
      parts.push(why, button(doc, "Обновить", () => { void this.snippet(item, host, this.request); }, "diag-small"));
    }
    const lines = answer.lines ?? [];
    if (lines.length) {
      const table = el(doc, "ol", "diag-code-lines");
      table.start = answer.first_line ?? 1;
      lines.forEach((line, index) => {
        const number = (answer.first_line ?? 1) + index;
        const row = el(doc, "li", "", line || " ");
        if (number === answer.target) {
          row.dataset.target = "true";
          row.setAttribute("aria-current", "true");
        }
        table.append(row);
      });
      parts.push(table);
      if (answer.truncated) parts.push(el(doc, "p", "diag-muted", "Длинные строки обрезаны."));
    }
    host.replaceChildren(...parts);
  }
}
