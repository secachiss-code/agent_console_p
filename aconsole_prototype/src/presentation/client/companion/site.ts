import { attach, bytesOf, uploading } from "./attach";
import { Card } from "./card";
import { contentOf, holds, insert, press, sendButton, significant } from "./insert";
import { markdownOf } from "./markdown";
import type { Delivery, DeliveryReply, FilePart, FromSite, Job, JobState, TabJob, ToSite } from "./messages";
import { sendPause } from "./pause";
import { echoes, matches, rulesOf, type SiteRules } from "./sites";

/**
 * Runs on the sites. A tab that AConsole did not open for a question is left alone.
 *
 * AConsole clicks send at most once per question, only with the grant of the daemon and only
 * within its window. "Sent" is said when the site shows the question in the conversation, or
 * when the field is empty after that click and a new answer has begun.
 */
const TICK_MS = 1000;
/** By the clock, not by ticks: Chrome wakes a hidden tab once a minute. */
const QUIET_MS = 5000;
/** The question itself is looked for first; then a new answer proves it as well. */
const ANSWER_PROOF_TICKS = 3;
/** How long an opened conversation may take to show its earlier messages. */
const HISTORY_TICKS = 15;
const RENEW_TICKS = 10;
/** How long a site may take to upload the files of a question. */
const UPLOAD_TICKS = 60;
/** After the click the site has this long to show the question, then a person decides. */
const CONFIRM_TICKS = 60;
/** Work that goes on without a person, so also in a hidden tab. */
const ALONE: readonly JobState[] = ["waiting", "inserted", "submitting", "sent", "answering"];
const PREPARING: readonly JobState[] = ["waiting", "inserted"];
const ask = (message: FromSite): Promise<unknown> => chrome.runtime.sendMessage(message);
const textOf = (element: HTMLElement | undefined): string => element?.innerText.trim() ?? "";

class SiteTask {
  private readonly rules: SiteRules;
  private readonly card = new Card();
  private job: Job;
  private state: JobState;
  /** The last answer before this question, and how many answers and questions there were. */
  private base: string;
  private before = Number.POSITIVE_INFINITY;
  private asked = Number.POSITIVE_INFINITY;
  /** How many places showed the text of the question before it was sent. */
  private echoed = Number.POSITIVE_INFINITY;
  /** This page was loaded after the click: its answers count only once the question is seen. */
  private unproven: boolean;
  /** One name for each answer on the page, however often it is taken. */
  private readonly names = new WeakMap<HTMLElement, string>();
  private seen = "";
  private quiet = 0;
  private changedAt = 0;
  private waited = 0;
  private ticks = 0;
  private taken = "";
  private note = "";
  private working = false;
  private pulsing = false;
  /** When the inserted question may be sent; 0 while nothing is planned. */
  private sendAt = 0;
  /** The attempt whose files were given to the site: they are never given twice. */
  private filed = "";

  constructor(found: TabJob) {
    this.rules = rulesOf(found.job.provider);
    this.job = found.job;
    this.state = found.state;
    this.base = found.base;
    this.unproven = found.state === "uncertain";
    // A new conversation held nothing before its first question.
    if (this.unproven && !found.job.resumed) this.echoed = 0;
    chrome.runtime.onMessage.addListener((raw, _sender, reply) => {
      const message = raw as ToSite;
      if (message.kind === "next") reply(this.next(message.found));
      else if (message.kind === "note") this.card.say(message.text);
      else if (message.attempt === this.job.attempt && (this.state === "taken" || this.state === "refused")) {
        this.state = message.error === "" ? "saved" : "refused";
        this.draw(message.error);
      }
    });
    this.draw();
    const timer = setInterval(() => {
      if (chrome.runtime.id === undefined) {
        clearInterval(timer);
        this.card.remove();
      } else if (!this.pulsing) {
        void this.tick();
        void this.pulse();
      }
    }, TICK_MS);
    void this.tick();
    void this.pulse();
  }

  /** The next question goes into this page, unless a person has moved to another conversation. */
  private next(found: TabJob): boolean {
    if (found.job.resumed && new URL(found.job.url).pathname !== window.location.pathname) return false;
    this.job = found.job;
    this.state = found.state;
    this.waited = HISTORY_TICKS;
    this.ticks = 0;
    this.unproven = false;
    this.sendAt = 0;
    this.note = "";
    this.draw();
    void this.tick();
    void this.pulse();
    return true;
  }

  /** The seconds of a hidden tab come from the worker: Chrome runs its timers once a minute. */
  private async pulse(): Promise<void> {
    if (this.pulsing) return;
    this.pulsing = true;
    try {
      while (document.hidden && ALONE.includes(this.state) && await ask({ kind: "pulse" }) === true) await this.tick();
    } catch {
      // The companion was updated or stopped: the timer of the page goes on.
    } finally {
      this.pulsing = false;
    }
  }

  private async tick(): Promise<void> {
    if (this.working) return;
    this.ticks += 1;
    if (PREPARING.includes(this.state) && this.ticks % RENEW_TICKS === 0) {
      // No click while the claim is being asked for.
      this.working = true;
      const kept = await this.renew().finally(() => { this.working = false; });
      if (!kept) return;
    }
    if (this.state === "waiting") {
      const field = this.field();
      if (field === undefined || !this.settled()) return;
      this.count();
      if (contentOf(field).trim() !== "") await this.hold("blocked", "field_busy");
      else await this.put(field);
      return;
    }
    if (this.state === "inserted" && this.sendAt !== 0) await this.sendInTime();
    if (this.state === "blocked" || this.state === "inserted") return;
    if (this.state === "needs_user" || this.state === "submitting" || this.state === "uncertain") await this.confirm();
    if (this.state === "uncertain" && this.unproven) return;
    if (["sent", "answering", "ready", "needs_user", "uncertain"].includes(this.state)) this.watch();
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

  /** What was on the page before this question. */
  private count(): void {
    const answers = matches(this.rules.answer);
    this.before = answers.length;
    this.asked = matches(this.rules.outgoing).length;
    this.echoed = echoes(this.job.prompt, this.rules.answer).length;
    this.base = textOf(answers.at(-1));
    this.seen = this.taken = "";
    this.quiet = 0;
  }

  private async put(field: HTMLElement, byPerson = false): Promise<void> {
    this.working = true;
    try {
      if (byPerson) this.count();
      const failure = await this.giveFiles(field);
      if (failure === "lost") return;
      if (failure !== "") {
        await this.hold("blocked", failure);
        return;
      }
      if (!await insert(field, this.job.prompt, this.rules.filesLongPaste)) {
        await this.hold("blocked", "insert_failed");
        return;
      }
      if (this.files.length > 0 && !byPerson && !await this.uploaded()) return;
      // Noted before any click: a tab that reloads must not send twice.
      await this.move("inserted");
      if (!this.job.send || byPerson) {
        await this.hold("needs_user", this.job.send ? "person_inserted" : "manual_send");
        return;
      }
      const pause = sendPause();
      this.sendAt = performance.now() + pause;
      this.card.say(`Текст вставлен. Отправлю через ${Math.ceil(pause / 1000)} с.`);
    } finally {
      this.working = false;
    }
  }

  private get files(): Job["files"] {
    return this.job.files ?? [];
  }

  /** Attach the files before the text; the reason why a person has to do it, or nothing. */
  private async giveFiles(field: HTMLElement): Promise<string> {
    if (this.files.length === 0 || this.filed === this.job.attempt) return "";
    this.filed = this.job.attempt;
    this.card.say("Прикладываю файлы…");
    const files = await this.load();
    // Loading may take longer than the claim lasts.
    if (!await this.renew()) return "lost";
    if (files === null) return "files_lost";
    return await attach(field, files, () => ask({ kind: "pulse" })) ? "" : "files_failed";
  }

  private async load(): Promise<File[] | null> {
    const files: File[] = [];
    for (const { id, name, mime } of this.files) {
      const parts: Uint8Array<ArrayBuffer>[] = [];
      let offset = 0;
      for (let last = false; !last;) {
        const part = await ask({ kind: "file", attempt: this.job.attempt, file: id, offset }).catch(() => null) as FilePart | null;
        if (part === null || part.error !== "" || part.data === "") return null;
        const bytes = bytesOf(part.data);
        parts.push(bytes);
        offset += bytes.length;
        last = part.last;
        if (parts.length % 20 === 0 && !await this.renew()) return null;
      }
      files.push(new File(parts, name, { type: mime }));
    }
    return files;
  }

  /** Sites keep the send button asleep while they upload; ``false`` when a person has to look. */
  private async uploaded(): Promise<boolean> {
    for (let tick = 1; tick <= UPLOAD_TICKS; tick += 1) {
      await ask({ kind: "pulse" });
      if (tick % RENEW_TICKS === 0 && !await this.renew()) return false;
      const button = matches(this.rules.send).at(-1);
      const asleep = button !== undefined && (button.matches(":disabled") || button.getAttribute("aria-disabled") === "true");
      if (tick >= 3 && !asleep && !uploading()) return true;
    }
    await this.hold("needs_user", "files_slow");
    return false;
  }

  /** For a site that takes files from a person only. */
  private async saveFiles(): Promise<void> {
    const files = await this.load();
    if (files === null) {
      this.card.say("AConsole не передала файлы. Подготовьте вопрос заново в панели «Web».");
      return;
    }
    for (const file of files) {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = file.name;
      // Told first, or this download would come back as a file of the site.
      await ask({ kind: "own", attempt: this.job.attempt, url: link.href });
      link.click();
      setTimeout(() => { URL.revokeObjectURL(link.href); }, 60_000);
    }
    this.card.say("Файлы сохранены в загрузки: приложите их к вопросу.");
  }

  /** The planned click, unless the person has sent or changed the text meanwhile. */
  private async sendInTime(): Promise<void> {
    const field = this.field();
    if (field === undefined || !holds(field, this.job.prompt)) {
      this.sendAt = 0;
      await this.hold("needs_user", "form_changed");
      return;
    }
    if (performance.now() < this.sendAt) return;
    this.sendAt = 0;
    this.working = true;
    try {
      await this.click();
    } finally {
      this.working = false;
    }
  }

  /** One click, granted by the daemon for this question, within its window. */
  private async click(): Promise<void> {
    this.card.say("Отправляю…");
    const button = await sendButton(() => matches(this.rules.send).at(-1));
    const field = this.field();
    if (field === undefined || !holds(field, this.job.prompt)) {
      await this.hold("blocked", "form_changed");
      return;
    }
    const reply = await this.deliver("begin_send", "");
    const started = performance.now();
    if (reply === null || !reply.granted) {
      await this.refused(reply);
      return;
    }
    await this.move("submitting");
    if (performance.now() - started > reply.windowMs || !holds(field, this.job.prompt)) {
      // Nothing was clicked; a person tells AConsole so in the panel.
      await this.deliver("uncertain", "window_missed");
      await this.move("uncertain", "Не успел отправить: откройте панель «Web» в AConsole и скажите, ушёл ли вопрос.");
      return;
    }
    press(field, button);
    this.ticks = 0;
  }

  private async refused(reply: DeliveryReply | null): Promise<void> {
    if (reply?.state === "needs_user") await this.move("needs_user");
    else if (reply?.state === "approval") await this.move("needs_user", "Вопрос агента ждёт решения в AConsole.");
    else await this.move("lost", reply?.reason ?? "AConsole не ответила");
  }

  /** The site has the question: it shows it, or it has begun to answer our click. */
  private async confirm(): Promise<void> {
    const proof = this.proof();
    if (proof !== "") {
      if ((await this.deliver("sent", proof))?.state === "sent") await this.move("sent");
      return;
    }
    if (this.state === "submitting" && this.ticks >= CONFIRM_TICKS) {
      await this.deliver("uncertain", "no_confirmation");
      await this.move("uncertain");
    }
  }

  private proof(): string {
    const clicked = this.state === "submitting";
    const outgoing = matches(this.rules.outgoing);
    const wanted = significant(this.job.prompt);
    // A reloaded page does not know how many there were: only the last one counts then.
    const fresh = this.asked === Number.POSITIVE_INFINITY ? outgoing.slice(-1) : outgoing.slice(this.asked);
    const seen = clicked ? "observed" : "observed_manual";
    // A sent question with files shows their names next to its text.
    const same = (text: string): boolean => this.files.length > 0 ? text.includes(wanted) : text === wanted;
    if (fresh.some((item) => same(significant(item.innerText)))) return seen;
    // The rest holds only once the question has left the field.
    const field = this.field();
    if (field !== undefined && holds(field, this.job.prompt)) return "";
    if (echoes(this.job.prompt, this.rules.answer).length > this.echoed) return seen;
    // An old answer of an opened conversation may come late: nothing seen before proves nothing.
    if (!clicked || this.ticks < ANSWER_PROOF_TICKS || (this.job.resumed && this.before === 0)) return "";
    const answers = matches(this.rules.answer);
    const text = textOf(answers.at(-1));
    return answers.length > this.before && text !== "" && text !== this.base ? "observed_answer" : "";
  }

  /** Keep the claim while the text is prepared; the daemon may have taken it back. */
  private async renew(): Promise<boolean> {
    const reply = await this.deliver("renew", "");
    if (reply?.state === "preparing") return true;
    if (reply?.state === "needs_user") {
      this.job = { ...this.job, send: false };
      await this.move(this.state === "waiting" ? "waiting" : "needs_user");
      return true;
    }
    await this.move("lost", "AConsole отменила этот вопрос.");
    return false;
  }

  /** A new answer that has not changed for some seconds, with no stop button, is finished. */
  private watch(): void {
    const all = matches(this.rules.answer);
    const text = textOf(all.at(-1));
    if (text === "" || text === this.taken || (all.length <= this.before && text === this.base)) return;
    const writing = text !== this.seen || matches(this.rules.stop).length > 0;
    this.seen = text;
    if (writing) this.changedAt = performance.now();
    if (performance.now() - this.changedAt < QUIET_MS) {
      // A site that does not show questions in a way we know still shows the answer.
      if (["sent", "needs_user", "uncertain"].includes(this.state)) void this.move("answering");
    } else if (this.state === "answering") {
      void this.move("ready");
      if (this.job.send) void this.take(false);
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
    const message: FromSite = { kind: "answer", attempt: this.job.attempt, reply, text, sessionUrl: window.location.href };
    const result = await ask(message) as { error?: string } | null;
    if (result?.error) await this.move("refused", result.error);
  }

  private field(): HTMLElement | undefined {
    return matches(this.rules.input).at(-1);
  }

  private async deliver(event: Delivery, reason: string): Promise<DeliveryReply | null> {
    return await ask({ kind: "deliver", attempt: this.job.attempt, event, reason }).catch(() => null) as DeliveryReply | null;
  }

  private async hold(state: JobState, reason: string): Promise<void> {
    await this.move(state);
    await this.deliver("needs_user", reason);
  }

  private async move(state: JobState, note = ""): Promise<void> {
    if (this.state === state && this.note === note) return;
    this.state = state;
    this.note = note;
    this.draw(note);
    await ask({ kind: "state", attempt: this.job.attempt, state, base: this.base, note });
  }

  private draw(error = ""): void {
    const { mode } = this.job;
    const texts: Record<JobState, string> = {
      waiting: "Жду поле ввода. Если сайт просит войти, войдите: текст вставится сам.",
      blocked: this.files.length > 0 && this.filed === this.job.attempt
        ? "Сайт не принял файлы или текст. Приложите файлы сами («Сохранить файлы») и нажмите «Вставить»."
        : "Не получилось вставить текст, или в поле уже что-то есть. «Вставить» заменит его содержимое.",
      inserted: "Текст вставлен.",
      needs_user: error || `Текст вставлен. Проверьте режим «${mode}» и отправьте сами: ответ я дождусь.`,
      submitting: "Отправляю…",
      sent: "Вопрос на сайте, жду ответ.",
      uncertain: error || "Не вижу вопроса в беседе. Если он ушёл, нажмите «Вопрос виден»; иначе решите в панели «Web».",
      answering: "Сайт отвечает…",
      ready: this.job.send ? "Ответ готов." : "Ответ готов. Если это ещё не итог, продолжайте на сайте.",
      taken: "Ответ передан. Если AConsole закрыта, он сохранится, когда вы её откроете.",
      saved: "Ответ в AConsole. Следующий вопрос придёт в эту же вкладку.",
      closed: "",
      lost: `Эта вкладка больше не ведёт вопрос${error ? `: ${error}` : "."}`,
      refused: `AConsole не сохранила ответ: ${error || "причина в панели «Web»"}`,
    };
    this.card.say(texts[this.state]);
    const put = ["Вставить", () => { const field = this.field(); if (field) void this.put(field, true); }] as const;
    const take = ["Забрать ответ", () => { void this.take(); }] as const;
    const copy = ["Скопировать текст", () => { void this.copy(this.job.prompt, "Текст скопирован."); }] as const;
    const check = ["Проверить сайт", () => { this.check(); }] as const;
    const seen = ["Вопрос виден", () => { void this.deliver("sent", "person").then((reply) => {
      if (reply?.state === "sent") void this.move("sent");
    }); }] as const;
    const save = this.files.length === 0 ? []
      : [["Сохранить файлы", () => { void this.saveFiles(); }] as const];
    if (this.state === "waiting") this.card.actions([copy, check]);
    else if (this.state === "blocked" || this.state === "needs_user") this.card.actions([put, copy, ...save, take, check]);
    else if (this.state === "uncertain") this.card.actions([seen, take, check]);
    else if (this.state === "lost") this.card.actions([check]);
    else this.card.actions([take, check]);
  }

  /** What the rules find here: counts only, never the text of a conversation. */
  private check(): void {
    const count = (name: string, selectors: readonly string[]): string => {
      const used = selectors.find((selector) => matches([selector]).length > 0);
      return `${name}: ${matches(selectors).length}${used === undefined ? "" : ` (${used})`}`;
    };
    const report = [`${this.job.provider} · ${chrome.runtime.getManifest().version_name}`,
      count("поле", this.rules.input), count("ответы", this.rules.answer), count("вопросы", this.rules.outgoing),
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
  // The tab may load faster than the companion notes its question.
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const found = await ask({ kind: "job" }) as TabJob | null;
    if (found !== null) {
      new SiteTask(found);
      return;
    }
    await new Promise((done) => { setTimeout(done, 400); });
  }
})();
