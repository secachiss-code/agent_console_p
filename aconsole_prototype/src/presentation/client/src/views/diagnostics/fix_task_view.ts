import type { FixDetail, FixItem } from "../../contracts/finding_fix";
import type { FixTokens } from "../../contracts/fix_batch";
import { messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { segmented } from "../../ui/glass";
import { markSegment } from "./problems_view";
import { button, el } from "./dom";
import { FixConsole } from "./fix_console";
import { FINAL, ITEM_STATES, number, seconds, STAGE_ORDER } from "./fix_words";

type Tab = "activity" | "console" | "changes" | "check" | "tokens";

/**
 * One fix of a batch: its stages with time, and the tabs that show what the
 * agent does, what the CLI prints, the changes, the check and the tokens.
 */
export class FixTaskView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly head: HTMLElement;
  private readonly stages: HTMLElement;
  private readonly panes: Record<Tab, HTMLElement>;
  private readonly activity: FixConsole;
  private readonly console: FixConsole;
  private tab: Tab = "activity";
  private item: FixItem | null = null;
  private diffFor = "";
  private headFor = "";
  private shownId = "";
  private readonly tabs: HTMLElement;

  constructor(
    doc: Document, private readonly client: WsClient,
    private readonly act: (action: string, item: FixItem) => void,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "fix-task");
    this.element.setAttribute("aria-label", "Текущая задача");
    this.head = el(doc, "header", "fix-task-head");
    this.stages = el(doc, "ol", "fix-stages");
    this.stages.setAttribute("aria-label", "Этапы");
    this.activity = new FixConsole(doc, client, ["activity", "stage", "state", "note"], "Действия агента");
    this.console = new FixConsole(doc, client, ["out", "err", "exit", "note"], "Вывод CLI");
    this.panes = {
      activity: this.activity.element, console: this.console.element,
      changes: el(doc, "div", "fix-changes"), check: el(doc, "div", "fix-check"),
      tokens: el(doc, "div", "fix-tokens"),
    };
    const tabs = this.tabs = segmented<Tab>(doc, "Сведения о задаче", [["activity", "Активность"],
      ["console", "Консоль CLI"], ["changes", "Изменения"], ["check", "Проверка"], ["tokens", "Токены"]],
    this.tab, (tab) => { this.tab = tab; this.render(); });
    const body = el(doc, "div", "fix-task-body");
    body.append(...Object.values(this.panes));
    this.element.append(this.head, this.stages, tabs, body);
  }

  show(item: FixItem | null, tokens?: FixTokens): void {
    this.item = item;
    this.element.hidden = item === null;
    if (item === null) return;
    if (item.fix_id !== this.shownId) {
      // A new task opens where it matters: the change of a decision, the log of work going on.
      this.shownId = item.fix_id;
      if (item.state === "review") this.tab = "changes";
      else if (item.state === "running") this.tab = "activity";
      markSegment(this.tabs, this.tab);
    }
    this.drawHead(item);
    this.drawStages(item);
    this.drawCheck(item);
    this.drawTokens(item, tokens);
    this.render();
  }

  private render(): void {
    const item = this.item;
    for (const [tab, pane] of Object.entries(this.panes)) pane.hidden = tab !== this.tab;
    if (item === null) return;
    const attempt = item.attempt_id ?? "";
    if (this.tab === "activity") void this.activity.follow(item.fix_id, attempt);
    if (this.tab === "console") void this.console.follow(item.fix_id, attempt);
    if (this.tab === "changes") void this.drawChanges(item);
  }

  private drawHead(item: FixItem): void {
    const key = JSON.stringify([item.fix_id, item.attempt_id, item.state, item.step, item.reason,
      item.model_reported, item.profile_id, item.model]);
    if (key === this.headFor) return;  // The buttons stay the same nodes between refreshes.
    this.headFor = key;
    const doc = this.doc;
    const target = item.target;
    const title = el(doc, "h4", "", `${target.rule} · ${target.path}:${target.line}`);
    const facts = [ITEM_STATES[item.state] ?? item.state, item.step ?? "",
      item.profile_id ? `${item.profile_id}${item.model ? ` · ${item.model}` : " · модель CLI по умолчанию"}` : "",
      item.model_reported && item.model_reported !== item.model ? `CLI сообщил: ${item.model_reported}` : "",
      item.attempt && item.attempt > 1 ? `попытка ${item.attempt}` : ""].filter(Boolean);
    const actions = el(doc, "div", "fix-task-actions");
    if (item.state === "review") {
      actions.append(button(doc, "Применить", () => { this.act("apply", item); }, "diag-primary"),
        button(doc, "Отклонить", () => { this.act("discard", item); }));
    }
    if (["failed", "conflict", "cancelled", "skipped", "discarded"].includes(item.state)) {
      actions.append(button(doc, "Повторить с другой моделью…", () => { this.act("retry", item); }));
    }
    if (item.state === "conflict" || item.state === "applied_unconfirmed") {
      actions.append(button(doc, "Перепроверить", () => { this.act("recheck", item); }));
    }
    this.head.replaceChildren(title, el(doc, "p", "diag-muted", facts.join(" · ")),
      el(doc, "p", "fix-target-message", target.message), actions);
    if (item.reason) this.head.append(el(doc, "p", "diag-reason", item.reason));
  }

  private drawStages(item: FixItem): void {
    const doc = this.doc;
    const spent = item.stages ?? {};
    const now = Date.now();
    const final = FINAL.includes(item.state) || item.state === "review";
    const tried = new Set(item.tried ?? []);
    const rows = STAGE_ORDER.filter(([id]) => id in spent || id === item.stage
      || (id === "model" && tried.has("model")) || (id === "safe" && tried.has("safe")))
      .map(([id, title]) => {
        const row = el(doc, "li", "fix-stage");
        const current = id === item.stage && item.state === "running";
        const ms = (spent[id] ?? 0) + (current && item.stage_at_ms ? now - item.stage_at_ms : 0);
        row.dataset.mark = current ? "now" : final && id === item.stage && item.state !== "review"
          && !FINAL.slice(0, 3).includes(item.state) ? "stop" : "done";
        const mark = row.dataset.mark === "now" ? "◐" : row.dataset.mark === "stop" ? "✕" : "✓";
        row.append(el(doc, "span", "fix-stage-mark", mark), el(doc, "span", "", title),
          el(doc, "span", "diag-muted", ms ? seconds(ms) : ""));
        if (current) row.setAttribute("aria-current", "step");
        return row;
      });
    this.stages.replaceChildren(...rows);
    if (!rows.length) this.stages.append(el(doc, "li", "diag-muted", "Ещё не начато."));
  }

  private async drawChanges(item: FixItem): Promise<void> {
    const key = `${item.fix_id}:${item.attempt_id ?? ""}:${item.state}`;
    if (key === this.diffFor) return;
    this.diffFor = key;
    const pane = this.panes.changes;
    pane.replaceChildren(el(this.doc, "p", "diag-loading", "Загрузка изменений…"));
    let detail: FixDetail;
    try {
      detail = await this.client.request("fix.detail", { fix_id: item.fix_id }) as FixDetail;
    } catch (error) {
      pane.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
      return;
    }
    if (this.diffFor !== key) return;
    pane.replaceChildren(...diffFiles(this.doc, detail.diff));
    if (!detail.diff) pane.append(el(this.doc, "p", "diag-empty", "Изменений нет."));
    if (detail.answer) {
      const answer = el(this.doc, "details");
      answer.append(el(this.doc, "summary", "", "Ответ агента"), el(this.doc, "pre", "diag-original", detail.answer));
      pane.append(answer);
    }
  }

  private drawCheck(item: FixItem): void {
    const doc = this.doc;
    const check = item.check;
    const pane = this.panes.check;
    if (!check) {
      pane.replaceChildren(el(doc, "p", "diag-muted", "Проверки копии ещё не было."));
      return;
    }
    const table = el(doc, "table", "fix-check-table");
    const rows: [string, string, string][] = [
      ["Замечаний этого правила", number(check.rule_before), number(check.rule_after)],
      ["Ошибок в файле", number(check.errors_before), number(check.errors_after)],
    ];
    const head = el(doc, "tr");
    for (const name of ["", "До", "После"]) head.append(el(doc, "th", "", name));
    table.append(head, ...rows.map((cells) => {
      const row = el(doc, "tr");
      row.append(...cells.map((text) => el(doc, "td", "", text)));
      return row;
    }));
    const confirmed: Record<string, string> = {
      yes: "Свежая проверка проекта подтвердила исправление.",
      no: "Свежая проверка проекта не подтвердила исправление.",
      "": "Подтверждение придёт после индексации и проверки проекта.",
    };
    pane.replaceChildren(table, el(doc, "p", "diag-muted", confirmed[check.confirmed ?? ""] ?? check.confirmed ?? ""));
  }

  private drawTokens(item: FixItem, tokens?: FixTokens): void {
    const doc = this.doc;
    const facts = el(doc, "dl", "fix-token-facts");
    const add = (name: string, value: string): void => { facts.append(el(doc, "dt", "", name), el(doc, "dd", "", value)); };
    add("Источник", item.usage === "canonical" ? "журнал CLI (точный)" : item.usage === "cli"
      ? "ответ CLI (предварительно)" : "нет данных");
    add("Входные новые", number(item.tokens_in));
    add("Чтение из кэша", number(item.tokens_cached));
    add("Запись в кэш", number(item.tokens_write));
    add("Выход", number(item.tokens_out));
    if (item.cost_usd) add("Стоимость", `$${item.cost_usd.toFixed(4)}`);
    if (item.provider_session) add("Сессия CLI", item.provider_session);
    const prompt = item.prompt;
    if (prompt) {
      add("Политика кэша", prompt.policy || "по умолчанию");
      add("Стабильный префикс", `${number(prompt.stable_bytes)} байт · ${prompt.stable_hash.slice(0, 12)}`);
      add("Переменная часть", `${number(prompt.tail_bytes)} байт`);
      add("Локальный кэш контекста", `попаданий ${prompt.local_hits ?? 0}, промахов ${prompt.local_misses ?? 0}`);
    }
    const parts: HTMLElement[] = [facts];
    if (tokens) {
      parts.push(el(doc, "h5", "", "Вся партия"), el(doc, "p", "diag-muted",
        `новые ${number(tokens.fresh_in)} · из кэша ${number(tokens.cache_read)} · в кэш ${number(tokens.cache_write)} · ` +
        `выход ${number(tokens.output)}${tokens.cost_usd ? ` · $${tokens.cost_usd.toFixed(4)}` : ""} · ` +
        `запусков ${tokens.runs ?? 0}, точных ${tokens.canonical_runs ?? 0}`));
    }
    this.panes.tokens.replaceChildren(...parts);
  }
}

/** A unified diff split by file, each file folded under its own heading. */
function diffFiles(doc: Document, diff: string): HTMLElement[] {
  const files: { name: string; lines: string[] }[] = [];
  for (const line of diff.split("\n")) {
    if (line.startsWith("--- ") && files.length && files.at(-1)!.lines.length === 0) continue;
    if (line.startsWith("+++ ")) {
      files.push({ name: line.slice(4).replace(/^b\//, ""), lines: [] });
      continue;
    }
    if (line.startsWith("--- ")) continue;
    if (!files.length) files.push({ name: "изменения", lines: [] });
    files.at(-1)!.lines.push(line);
  }
  return files.filter((file) => file.lines.some(Boolean)).map((file) => {
    const box = el(doc, "details", "fix-diff-file");
    box.open = files.length <= 3;
    const added = file.lines.filter((line) => line.startsWith("+")).length;
    const removed = file.lines.filter((line) => line.startsWith("-")).length;
    box.append(el(doc, "summary", "", `${file.name} · +${added} −${removed}`));
    const code = el(doc, "pre", "fix-diff");
    for (const line of file.lines) {
      const row = el(doc, "span", "", `${line}\n`);
      row.dataset.kind = line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : line.startsWith("@@") ? "hunk" : "";
      code.append(row);
    }
    box.append(code);
    return box;
  });
}
