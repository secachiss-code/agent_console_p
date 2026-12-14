import { Card } from "./card";
import { contentOf, insert, send } from "./insert";
import { markdownOf } from "./markdown";
import type { FromSite, Job, JobState, TabJob, ToSite } from "./messages";
import { matches, rulesOf, type SiteRules } from "./sites";

/** Runs on the sites. A tab that AConsole did not open for a task is left alone. */
const TICK_MS = 1000;
const QUIET_TICKS = 5;
/** How long an opened conversation may take to show its earlier messages. */
const HISTORY_TICKS = 15;
const ask = (message: FromSite): Promise<unknown> => chrome.runtime.sendMessage(message);
const textOf = (element: HTMLElement | undefined): string => element?.innerText.trim() ?? "";

class SiteTask {
  private readonly rules: SiteRules;
  private readonly card = new Card();
  private job: Job;
  private state: JobState;
  /** The last answer before this question, and how many there were. */
  private base: string;
  private before = Number.POSITIVE_INFINITY;
  /** One name for each answer on the page, however often it is taken. */
  private readonly names = new WeakMap<HTMLElement, string>();
  private seen = "";
  private quiet = 0;
  private waited = 0;
  private taken = "";
  private working = false;

  constructor(found: TabJob) {
    this.rules = rulesOf(found.job.provider);
    this.job = found.job;
    this.state = found.state;
    this.base = found.base;
    chrome.runtime.onMessage.addListener((raw, _sender, reply) => {
      const message = raw as ToSite;
      if (message.kind === "next") reply(this.next(message.found));
      else if (message.task === this.job.task && (this.state === "taken" || this.state === "refused")) {
        this.state = message.error === "" ? "saved" : "refused";
        this.draw(message.error);
      }
    });
    this.draw();
    const timer = setInterval(() => {
      if (chrome.runtime.id === undefined) {
        clearInterval(timer);
        this.card.remove();
      } else void this.tick();
    }, TICK_MS);
    void this.tick();
  }

  /** The next question goes into this page, unless a person has moved to another conversation. */
  private next(found: TabJob): boolean {
    if (found.job.resumed && new URL(found.job.url).pathname !== window.location.pathname) return false;
    this.job = found.job;
    this.state = found.state;
    this.waited = HISTORY_TICKS;
    this.draw();
    void this.tick();
    return true;
  }

  private async tick(): Promise<void> {
    if (this.working) return;
    if (this.state === "waiting") {
      const field = this.field();
      if (field === undefined || !this.settled()) return;
      if (contentOf(field).trim() !== "") void this.move("blocked");
      else await this.put(field, this.job.send);
      return;
    }
    if (this.state === "blocked") return;
    this.watch();
  }

  /** Earlier messages that come after the question would be taken for its answer. */
  private settled(): boolean {
    if (!this.job.resumed || this.waited >= HISTORY_TICKS) return true;
    this.waited += 1;
    const last = textOf(matches(this.rules.answer).at(-1));
    this.quiet = last !== "" && last === this.seen ? this.quiet + 1 : 0;
    this.seen = last;
    return this.quiet >= 2;
  }

  private async put(field: HTMLElement, sending = false): Promise<void> {
    this.working = true;
    try {
      const answers = matches(this.rules.answer);
      this.before = answers.length;
      this.base = textOf(answers.at(-1));
      this.seen = this.taken = "";
      this.quiet = 0;
      if (!await insert(field, this.job.prompt, this.rules.filesLongPaste)) {
        void this.move("blocked");
        return;
      }
      // Noted before the click: a tab that reloads must not send twice.
      await this.move("inserted");
      if (!sending) return;
      this.card.say("Отправляю…");
      if (await send(() => this.field(), () => matches(this.rules.send).at(-1))) {
        this.card.say("Отправлено, жду ответ.");
      } else this.card.say("Не получилось отправить. Нажмите кнопку отправки сами, ответ я дождусь.");
    } finally {
      this.working = false;
    }
  }

  /** A new answer that has not changed for some seconds, with no stop button, is finished. */
  private watch(): void {
    const all = matches(this.rules.answer);
    const text = textOf(all.at(-1));
    if (text === "" || text === this.taken || (all.length <= this.before && text === this.base)) return;
    const writing = text !== this.seen || matches(this.rules.stop).length > 0;
    this.seen = text;
    this.quiet = writing ? 0 : this.quiet + 1;
    if (this.quiet < QUIET_TICKS) void this.move("answering");
    else if (this.state === "answering") {
      void this.move("ready");
      if (this.job.auto) void this.take(false);
    }
  }

  private async take(chosenByHand = true): Promise<void> {
    const selection = chosenByHand ? window.getSelection() : null;
    const chosen = selection !== null && !selection.isCollapsed && selection.rangeCount > 0
      ? selection.getRangeAt(0).cloneContents() : undefined;
    const last = matches(this.rules.answer).at(-1);
    const part = chosen ?? last;
    const text = part === undefined ? "" : markdownOf(part);
    if (text === "") {
      this.card.say("Не нашёл ответ на странице. Выделите его мышью и нажмите «Забрать ответ» ещё раз.");
      return;
    }
    this.taken = textOf(last);
    const reply = (last && this.names.get(last)) ?? crypto.randomUUID();
    if (last) this.names.set(last, reply);
    // After a reload this answer is an old one.
    this.base = this.taken;
    await this.move("taken");
    await ask({ kind: "answer", task: this.job.task, reply, text, sessionUrl: window.location.href });
  }

  private field(): HTMLElement | undefined {
    return matches(this.rules.input).at(-1);
  }

  private async move(state: JobState): Promise<void> {
    if (this.state === state) return;
    this.state = state;
    this.draw();
    await ask({ kind: "state", task: this.job.task, state, base: this.base });
  }

  private draw(error = ""): void {
    const { mode, auto } = this.job;
    const texts: Record<JobState, string> = {
      waiting: "Жду поле ввода. Если сайт просит войти, войдите: текст вставится сам.",
      blocked: "Не получилось вставить текст, или в поле уже что-то есть. «Вставить» заменит его содержимое.",
      inserted: `Текст вставлен. Проверьте режим: «${mode}». Затем отправьте сами.`,
      answering: "Сайт отвечает…",
      ready: auto ? "Ответ готов." : "Ответ готов. Если это ещё не итог, например план исследования, продолжайте на сайте.",
      taken: "Ответ передан. Если AConsole закрыта, он сохранится, когда вы её откроете.",
      saved: "Ответ в AConsole. Следующий вопрос придёт в эту же вкладку.",
      closed: "",
      refused: `AConsole не сохранила ответ: ${error || "причина в панели «Web»"}`,
    };
    this.card.say(texts[this.state]);
    const put = ["Вставить", () => { const field = this.field(); if (field) void this.put(field); }] as const;
    const take = ["Забрать ответ", () => { void this.take(); }] as const;
    const copy = ["Скопировать текст", () => { void this.copy(this.job.prompt, "Текст скопирован."); }] as const;
    const check = ["Проверить сайт", () => { this.check(); }] as const;
    if (this.state === "waiting") this.card.actions([copy, check]);
    else if (this.state === "blocked") this.card.actions([put, copy, take, check]);
    else this.card.actions([take, check]);
  }

  /** What the rules find here: counts only, never the text of a conversation. */
  private check(): void {
    const count = (name: string, selectors: readonly string[]): string => {
      const used = selectors.find((selector) => matches([selector]).length > 0);
      return `${name}: ${matches(selectors).length}${used === undefined ? "" : ` (${used})`}`;
    };
    const report = [`${this.job.provider} · ${chrome.runtime.getManifest().version_name}`,
      count("поле", this.rules.input), count("ответы", this.rules.answer),
      count("отправка", this.rules.send), count("идёт ответ", this.rules.stop), `состояние: ${this.state}`].join("\n");
    void this.copy(report, `${report}\n\nСкопировано.`);
  }

  private async copy(text: string, note: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      this.card.say(note);
    } catch {
      this.card.say("Браузер не дал скопировать текст.");
    }
  }
}

void (async () => {
  // The tab may load faster than the companion notes its task.
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const found = await ask({ kind: "job" }) as TabJob | null;
    if (found !== null) {
      new SiteTask(found);
      return;
    }
    await new Promise((done) => { setTimeout(done, 400); });
  }
})();
