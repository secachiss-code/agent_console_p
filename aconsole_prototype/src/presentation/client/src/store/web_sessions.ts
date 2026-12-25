import type { WebState, WebTaskView } from "../contracts/web";
import type { JobState } from "../../companion/messages";
import type { WsClient } from "../transport/ws_client";
import type { CompanionLink } from "./companion_link";

/** The built-in agent of a Web session, as the daemon names it (contracts/web_session.py). */
export const WEB_PROFILE = "aconsole-web";
/** The title that the first question replaces. */
export const WEB_TITLE = "Новый веб-диалог";

/** The state of the head question of a conversation, as the daemon knows it. */
const HEADS: Readonly<Record<string, string>> = {
  approval: "вопрос агента ждёт вашего решения в разрешениях", queued: "в очереди",
  preparing: "готовлю вопрос…", needs_user: "нужны вы", submitting: "отправляю…",
  sent: "ждёт ответа", uncertain: "неизвестно, ушёл ли вопрос",
};
const REASONS: Readonly<Record<string, string>> = {
  field_busy: "в поле сайта уже есть текст", insert_failed: "текст не вставился", form_changed: "поле изменилось",
  files_failed: "сайт не принял файл: приложите его на сайте сами", files_lost: "файл не передался на сайт",
  files_slow: "файл всё ещё загружается на сайт",
  manual_send: "отправьте вопрос на сайте сами", person_inserted: "отправьте вопрос на сайте сами",
  auto_off: "автоотправка выключена: отправьте сами", tab_closed: "вкладка сайта закрыта",
  no_confirmation: "сайт не показал вопрос после отправки", document_changed: "страница сайта перезагрузилась после отправки",
  window_missed: "отправка не успела", migrated: "перенесён из прошлой версии: сверьте на сайте",
  run_ended: "запуск агента закончился", policy_changed: "правила для агентов изменились",
  payload_too_large: "текст длиннее предела", prepared_again: "текст будет собран заново",
  manual: "отправьте вопрос на сайте, ответ добавьте ниже", not_sent: "вопрос не ушёл",
  closed: "беседа закрыта",
};
/** What the companion sees in the tab of a conversation, until the answer is here. */
const ON_SITE: Readonly<Partial<Record<JobState, string>>> = {
  waiting: "подключаюсь…", answering: "формируется ответ…",
  ready: "ответ готов: нажмите «Забрать ответ» на сайте", taken: "забираю ответ…",
  refused: "ответ не сохранён", closed: "вкладка сайта закрыта до ответа", lost: "вкладка сайта больше не ведёт вопрос",
};

type Seen = Pick<CompanionLink, "states" | "errors"> | null;

/** The head question decides what is shown: the daemon knows it, the tab adds what it sees. */
export function webProgress(task: WebTaskView, companion: Seen): string {
  const live = companion?.states.get(task.task_id);
  const error = companion?.errors.get(task.task_id);
  const state = task.head_state ?? "";
  const reason = REASONS[task.head_reason ?? ""] ?? "";
  let text = state === "" ? "" : HEADS[state] ?? state;
  const seen = live === undefined ? undefined : ON_SITE[live];
  // What the tab sees is newer than the head state while the question is on its way.
  const answering = live === "answering" || live === "ready" || live === "taken";
  if (seen !== undefined && state !== "" && (["preparing", "submitting", "sent"].includes(state) || answering)) text = seen;
  else if (reason) text = `${text}: ${reason}`;
  if ((task.waiting ?? 0) > 0) text = `${text} · ещё ${task.waiting} в очереди`;
  const who = task.origin_session?.startsWith("concept:") ? "концепция" : "агент";
  const shown = task.origin_session ? `${who} · ${text || "ответ получен"}` : text;
  return error ? `${shown}: ${error}` : shown;
}

/** Whether the dialog stands still until a person does something. */
export function webNeedsPerson(task: WebTaskView, companion: Seen): boolean {
  return companion?.errors.has(task.task_id) === true ||
    (Boolean(task.head_state) && companion?.states.get(task.task_id) === "ready") ||
    ["approval", "needs_user", "uncertain"].includes(task.head_state ?? "");
}

/** Where the conversation of a session goes on: the dialog that a person asked last. */
export function currentDialog(tasks: readonly WebTaskView[]): WebTaskView | undefined {
  return tasks.reduce<WebTaskView | undefined>((best, task) =>
    best === undefined || (task.asked_at_ms ?? 0) > (best.asked_at_ms ?? 0) ? task : best, undefined);
}

/** What the row of a Web session says. */
export interface WebActivity {
  readonly site: string;
  readonly text: string;
  readonly busy: boolean;
  readonly action: boolean;
}

/** The dialogs of the Web sessions of one project, for the rows of the sidebar. */
export class WebSessions {
  private state: WebState | null = null;
  private loading = false;
  private again = false;
  private received = 0;
  private disposed = false;
  private readonly stop: () => void;

  constructor(private readonly client: WsClient, private readonly companion: CompanionLink,
    private readonly changed: () => void) {
    this.stop = companion.subscribe(() => {
      if (companion.received !== this.received) void this.refresh();
      else changed();
    });
  }

  /** Read the dialogs again; calls made meanwhile become one more reading. */
  async refresh(): Promise<void> {
    if (this.loading) {
      this.again = true;
      return;
    }
    this.loading = true;
    try {
      do {
        this.again = false;
        this.received = this.companion.received;
        const state = await this.client.request("web.list", {}) as WebState;
        if (this.disposed) return;
        this.state = state;
        this.changed();
      } while (this.again);
    } catch {
      // The next notice or reconnect reads again; the rows keep what is known.
    } finally {
      this.loading = false;
    }
  }

  of(sessionId: string): WebActivity | undefined {
    const own = this.state?.tasks.filter((task) => task.session_id === sessionId) ?? [];
    const task = own.find((item) => webNeedsPerson(item, this.companion)) ?? currentDialog(own);
    if (task === undefined) return undefined;
    return {
      site: this.state?.providers.find((item) => item.id === task.provider_id)?.title ?? task.provider_id,
      text: webProgress(task, this.companion),
      busy: Boolean(task.head_state),
      action: webNeedsPerson(task, this.companion),
    };
  }

  dispose(): void {
    this.disposed = true;
    this.stop();
  }
}
