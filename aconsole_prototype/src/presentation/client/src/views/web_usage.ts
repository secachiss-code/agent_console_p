import type { WebUsage, WebUsageRow } from "../contracts/web_work";
import type { WsClient } from "../transport/ws_client";
import type { UsagePeriod, UsageScope } from "./usage_report_model";

const COLUMNS: readonly (readonly [string, (row: WebUsageRow) => number, string])[] = [
  ["Вопросы", (row) => row.questions, "Вопросы, которые ушли на сайт"],
  ["Служебные", (row) => row.service, "Ходы с результатами инструментов: они тоже тратят лимит сайта"],
  ["Отправлено ≈", (row) => row.sent, "Токены текста, который AConsole вставила на сайт"],
  ["Получено ≈", (row) => row.received, "Токены ответов"],
  ["Перечитано ≈", (row) => row.context, "Весь видимый текст диалога при каждом вопросе. Сайт мог прочитать меньше: длинные диалоги он сокращает сам"],
  ["За 5 часов", (row) => row.last_5h, "Все отправки за последние 5 часов"],
  ["За сутки", (row) => row.last_24h, "Все отправки за последние 24 часа"],
];

/** Web dialogs next to the exact numbers of the CLIs, and never added to them. */
export class WebUsageView {
  private readonly root: HTMLElement;
  private revision = 0;

  constructor(private readonly host: HTMLElement, private readonly client: WsClient) {
    this.root = host.ownerDocument.createElement("section");
    this.root.className = "web-usage";
    this.root.hidden = true;
    host.append(this.root);
  }

  async load(scope: UsageScope, session: string, period: UsagePeriod): Promise<void> {
    const revision = ++this.revision;
    const answer = await this.client.request("web.usage", {
      from_ms: midnight(period.from), to_ms: midnight(period.to), session_id: scope === "session" ? session : "",
    }).catch(() => null) as WebUsage | null;
    if (revision !== this.revision) return;
    this.draw(Array.isArray(answer?.rows) ? answer.rows : [], scope);
  }

  private draw(rows: readonly WebUsageRow[], scope: UsageScope): void {
    const doc = this.host.ownerDocument;
    this.root.hidden = rows.length === 0;
    if (rows.length === 0) return;
    const title = doc.createElement("h3");
    title.textContent = scope === "session" ? "Web в этой сессии, оценка" : "Web в этом проекте, оценка";
    const note = doc.createElement("p");
    note.className = "settings-hint";
    note.textContent = "Сайты не сообщают расход, поэтому токены посчитаны по видимому тексту. Не входят файлы, "
      + "скрытые рассуждения, страницы поиска и системный текст сайта. С расходом CLI эти числа не складываются.";
    const table = doc.createElement("table");
    const head = table.createTHead().insertRow();
    for (const [name, , hint] of [["Сайт", null, ""] as const, ...COLUMNS]) {
      const cell = doc.createElement("th");
      cell.scope = "col";
      cell.textContent = name;
      cell.title = hint;
      head.append(cell);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const line = body.insertRow();
      const site = line.insertCell();
      site.dataset.label = "Сайт";
      site.textContent = row.title;
      for (const [name, value] of COLUMNS) {
        const cell = line.insertCell();
        cell.dataset.label = name;
        cell.textContent = value(row).toLocaleString("ru");
      }
    }
    const scroll = doc.createElement("div");
    scroll.className = "web-usage-table";
    scroll.append(table);
    this.root.replaceChildren(title, note, scroll);
  }
}

/** The local midnight that begins ``day``. */
function midnight(day: string): number {
  return new Date(`${day}T00:00:00`).getTime();
}
