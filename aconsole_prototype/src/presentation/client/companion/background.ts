import {
  PROTOCOL, pageMessage, siteMessage, type Answer, type Delivery, type DeliveryReply, type FilePart, type FromPage,
  type Download, type FromSite, type Job, type JobState, type TabJob, type ToPage, type ToSite,
} from "./messages";
import { LIMITS_KEY, SHOWN_KEY, keptRows, merge, severity, tightest, type LimitRow } from "./limits";

/**
 * Keeps which tab works on which attempt, and answers until AConsole has saved them.
 * The browser may stop this worker at any moment, so nothing lives only in memory.
 * A tab belongs to an attempt by its id and the id of its top document: after a reload of the
 * browser or of the companion an old tab id proves nothing, and no click is allowed again.
 */
const manifest = chrome.runtime.getManifest();
const PAGES = manifest.content_scripts[0]?.matches ?? [];
const KEPT_MS = 14 * 24 * 3600 * 1000;
const PULSE_MS = 1000;
const IDLE: readonly JobState[] = ["saved", "refused", "closed", "lost"];
const AFTER_CLICK: readonly JobState[] = ["submitting", "uncertain"];

const jobKey = (tab: number): string => `job:${tab}`;
let serial: Promise<unknown> = Promise.resolve();

/** One choice of a tab at a time, so two attempts never take the same one. */
function inOrder<T>(work: () => Promise<T>): Promise<T> {
  const next = serial.then(work, work);
  serial = next.catch(() => undefined);
  return next;
}

async function jobOf(tab: number): Promise<TabJob | null> {
  const key = jobKey(tab);
  return ((await chrome.storage.session.get(key))[key] as TabJob | undefined) ?? null;
}

async function jobs(): Promise<(readonly [number, TabJob])[]> {
  return Object.entries(await chrome.storage.session.get(null))
    .filter(([key]) => key.startsWith("job:")).map(([key, value]) => [Number(key.slice(4)), value as TabJob]);
}

async function instance(): Promise<string> {
  const found = (await chrome.storage.local.get("instance"))["instance"];
  if (typeof found === "string") return found;
  const made = crypto.randomUUID();
  await chrome.storage.local.set({ instance: made });
  return made;
}

async function tell(message: ToPage): Promise<void> {
  for (const tab of await chrome.tabs.query({ url: [...PAGES] })) {
    // A page that is still loading asks for everything itself with "hello".
    if (tab.id !== undefined) await chrome.tabs.sendMessage(tab.id, message).catch(() => undefined);
  }
}

/** Ask an AConsole page of the project to tell the daemon; the page that claimed the job first. */
async function deliver(job: Job, event: Delivery, reason: string): Promise<DeliveryReply | null> {
  return throughPage<DeliveryReply>(job, { kind: "deliver", project: job.project, task: job.task,
    question: job.question, attempt: job.attempt, event, reason });
}

async function throughPage<T extends object>(job: Job, message: ToPage): Promise<T | null> {
  const pages = (await chrome.tabs.query({ url: [...PAGES] })).map((tab) => tab.id)
    .filter((id): id is number => id !== undefined).sort((a, b) => Number(b === job.page) - Number(a === job.page));
  for (const page of pages) {
    const reply = await chrome.tabs.sendMessage(page, message).catch(() => null) as T | null;
    if (reply !== null && typeof reply === "object") return reply;
  }
  return null;
}

/** News of an attempt that the tab has left already are dropped. */
async function mark(tab: number, attempt: string, change: Partial<TabJob>, note = ""): Promise<TabJob | null> {
  const found = await jobOf(tab);
  if (found === null || found.job.attempt !== attempt) return null;
  const next: TabJob = { ...found, ...change };
  await chrome.storage.session.set({ [jobKey(tab)]: next });
  await tell({ kind: "state", project: found.job.project, task: found.job.task, question: found.job.question,
    state: next.state, note });
  return next;
}

/**
 * Give an attempt to the tab of its conversation, or to a tab of the same site that is done,
 * or to a new one. So a site has one tab, however many questions there are.
 */
async function handOver(job: Job, sender: ChromeSender): Promise<boolean> {
  return inOrder(async () => {
    const known = await jobs();
    if (known.some(([, item]) => item.job.attempt === job.attempt)) return true;
    const given: Job = { ...job, page: sender.tab?.id };
    // The tab of the conversation takes its next attempt whatever it was doing: the old one is over.
    const same = known.find(([, item]) => item.job.task === job.task);
    const tab = same?.[0]
      ?? known.find(([, item]) => item.job.provider === job.provider && IDLE.includes(item.state))?.[0];
    if (tab !== undefined) {
      const kept = same !== undefined ? same[1].document : "";
      const found: TabJob = { job: given, state: "waiting", base: "", document: kept, granted: false };
      await chrome.storage.session.set({ [jobKey(tab)]: found });
      await tell({ kind: "state", project: job.project, task: job.task, question: job.question, state: "waiting", note: "" });
      const taken = kept === "" ? false : await chrome.tabs.sendMessage(tab, { kind: "next", found } satisfies ToSite,
        { documentId: kept }).catch(() => false);
      // The app remains the active tab, even when the site needs a fresh document.
      if (taken !== true) {
        await chrome.storage.session.set({ [jobKey(tab)]: { ...found, document: "" } });
        await chrome.tabs.update(tab, { url: job.url });
      }
      return true;
    }
    const opened = await chrome.tabs.create({
      url: job.url, active: false, windowId: sender.tab?.windowId,
    });
    if (opened.id === undefined) return false;
    await chrome.storage.session.set({ [jobKey(opened.id)]: { job: given, state: "waiting", base: "", document: "", granted: false } });
    await tell({ kind: "state", project: job.project, task: job.task, question: job.question, state: "waiting", note: "" });
    return true;
  });
}

/** Downloads that the companion started for a person; the worker lives long enough between the two. */
const own = new Set<string>();

/**
 * A person downloads from the tab they look at. Only a tab with a question of AConsole counts:
 * other tabs, of the same site too, are none of its business.
 */
async function downloading(item: ChromeDownload): Promise<void> {
  if (own.delete(item.url)) return;
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const found = tab?.id === undefined ? null : await jobOf(tab.id);
  if (tab?.id === undefined || found === null) return;
  await chrome.storage.session.set({ [`download:${item.id}`]: { tab: tab.id, job: found.job } });
  if (item.state === "complete") await downloaded(item.id);
}

async function downloaded(id: number): Promise<void> {
  const key = `download:${id}`;
  const from = (await chrome.storage.session.get(key))[key] as { readonly tab: number; readonly job: Job } | undefined;
  const item = (await chrome.downloads.search({ id }))[0];
  if (from === undefined || item === undefined) return;
  await chrome.storage.session.remove(key);
  const { job, tab } = from;
  const download: Download = { id: crypto.randomUUID(), project: job.project, task: job.task,
    question: job.question, path: item.filename, takenAt: Date.now() };
  await chrome.storage.local.set({ [`file:${download.id}`]: download });
  await chrome.storage.session.set({ [`filing:${download.id}`]: tab });
  await say(tab, `Файл «${nameOf(download)}» скачан. Передам его в AConsole, когда она открыта.`);
  await tell({ kind: "download", download });
}

/** The daemon has the file, or has refused it: then it is still in the downloads of the browser. */
async function filed(id: string, error: string): Promise<void> {
  const [key, place] = [`file:${id}`, `filing:${id}`];
  const download = (await chrome.storage.local.get(key))[key] as Download | undefined;
  const tab = (await chrome.storage.session.get(place))[place] as number | undefined;
  await chrome.storage.local.remove(key);
  await chrome.storage.session.remove(place);
  if (download === undefined || tab === undefined) return;
  await say(tab, error === "" ? `Файл «${nameOf(download)}» в сессии AConsole, под ответом.`
    : `AConsole не взяла файл «${nameOf(download)}»: ${error}`);
}

const nameOf = (download: Download): string => download.path.split(/[\\/]/).at(-1) ?? "";

async function say(tab: number, text: string): Promise<void> {
  await chrome.tabs.sendMessage(tab, { kind: "note", text } satisfies ToSite).catch(() => undefined);
}

async function downloads(): Promise<Download[]> {
  const kept: Download[] = [];
  for (const [key, value] of Object.entries(await chrome.storage.local.get(null))) {
    if (!key.startsWith("file:")) continue;
    const download = value as Download;
    if (Date.now() - download.takenAt > KEPT_MS) await chrome.storage.local.remove(key);
    else kept.push(download);
  }
  return kept;
}

async function answers(): Promise<Answer[]> {
  const kept: Answer[] = [];
  for (const [key, value] of Object.entries(await chrome.storage.local.get(null))) {
    if (!key.startsWith("answer:")) continue;
    const answer = value as Answer;
    if (Date.now() - answer.takenAt > KEPT_MS) await chrome.storage.local.remove(key);
    else kept.push(answer);
  }
  return kept;
}

/** The folder holds newer files: read them, but never in a loop or under an attempt at work. */
async function refresh(version: string): Promise<void> {
  if (version === "" || version === manifest.version_name) return;
  if ((await chrome.storage.local.get("tried"))["tried"] === version) return;
  if ((await jobs()).some(([, item]) => !IDLE.includes(item.state))) return;
  await chrome.storage.local.set({ tried: version });
  chrome.runtime.reload();
}

async function fromPage(message: FromPage, sender: ChromeSender): Promise<unknown> {
  if (message.kind === "hello") {
    const page = sender.tab?.id;
    if (page === undefined) return null;
    await chrome.tabs.sendMessage(page, { kind: "ready", version: manifest.version_name, protocol: PROTOCOL,
      instance: await instance() } satisfies ToPage);
    for (const answer of await answers()) await chrome.tabs.sendMessage(page, { kind: "answer", answer } satisfies ToPage);
    for (const download of await downloads()) {
      await chrome.tabs.sendMessage(page, { kind: "download", download } satisfies ToPage);
    }
    for (const [, { job, state }] of await jobs()) {
      await chrome.tabs.sendMessage(page, { kind: "state", project: job.project, task: job.task,
        question: job.question, state, note: "" } satisfies ToPage);
    }
    await refresh(message.version);
    return null;
  }
  if (message.kind === "send") return handOver(message.job, sender);
  if (message.kind === "reveal") {
    // Only a person's explicit request may select an existing site tab. Never navigate it here.
    return inOrder(async () => {
      const match = (await jobs()).find(([, { job, state }]) => job.project === message.project
        && job.task === message.task && job.question === message.question && !IDLE.includes(state));
      if (match) await chrome.tabs.update(match[0], { active: true });
      return null;
    });
  }
  if (message.kind === "limits") return keepLimits(message.rows);
  if (message.kind === "filed") return inOrder(() => filed(message.id, message.error));
  // A refused answer stays: it may be the only copy.
  if (message.error === "") await chrome.storage.local.remove(`answer:${message.id}`);
  for (const [tab, found] of await jobs()) {
    if (found.job.attempt !== message.attempt || (found.state !== "taken" && found.state !== "refused")) continue;
    await mark(tab, found.job.attempt, { state: message.error === "" ? "saved" : "refused" }, message.error);
    await chrome.tabs.sendMessage(tab, { kind: "result", attempt: found.job.attempt, error: message.error } satisfies ToSite,
      { documentId: found.document }).catch(() => undefined);
  }
  return null;
}

/** The job of this document; a new document of the tab may prepare again only before a click. */
async function bind(tab: number, document: string | undefined): Promise<TabJob | null> {
  const found = await jobOf(tab);
  if (found === null || IDLE.includes(found.state)) return null;
  if (document === undefined) {
    // The document cannot be told apart: AConsole never clicks here.
    return mark(tab, found.job.attempt, { job: { ...found.job, send: false } });
  }
  if (found.document === document || found.document === "") {
    return found.document === document ? found : mark(tab, found.job.attempt, { document });
  }
  // A page loaded after the click never clicks again. It looks for the question and then waits for
  // the answer; if the question is not there, a person says what happened.
  if (found.state === "submitting") {
    const moved = await mark(tab, found.job.attempt, { document, state: "uncertain" });
    await deliver(found.job, "uncertain", "document_changed");
    return moved;
  }
  // Before the text was sent the new page prepares it again; after that it only waits for the answer.
  const before: readonly JobState[] = ["waiting", "blocked", "inserted"];
  return mark(tab, found.job.attempt, { document, state: before.includes(found.state) ? "waiting" : found.state });
}

async function fromSite(message: FromSite, tab: number, sender: ChromeSender): Promise<unknown> {
  if (message.kind === "job") return bind(tab, sender.documentId);
  if (message.kind === "pulse") return new Promise((done) => { setTimeout(() => { done(true); }, PULSE_MS); });
  const found = await jobOf(tab);
  if (found === null || found.job.attempt !== message.attempt || found.document !== (sender.documentId ?? found.document)) {
    return null;
  }
  if (message.kind === "own") {
    own.add(message.url);
    return true;
  }
  if (message.kind === "state") return mark(tab, message.attempt, { state: message.state, base: message.base }, message.note);
  if (message.kind === "deliver") {
    const reply = await deliver(found.job, message.event, message.reason);
    if (message.event === "begin_send" && reply?.granted === true) await mark(tab, message.attempt, { granted: true });
    return reply;
  }
  if (message.kind === "file") {
    return throughPage<FilePart>(found.job, { kind: "file", project: found.job.project, task: found.job.task,
      question: found.job.question, attempt: found.job.attempt, file: message.file, offset: message.offset });
  }
  const answer: Answer = {
    id: crypto.randomUUID(), reply: message.reply, project: found.job.project, task: found.job.task,
    question: found.job.question, attempt: found.job.attempt, text: message.text, sessionUrl: message.sessionUrl,
    takenAt: Date.now(),
  };
  try {
    await chrome.storage.local.set({ [`answer:${answer.id}`]: answer });
  } catch {
    return { error: "В хранилище расширения нет места: скопируйте ответ и вставьте его в AConsole вручную." };
  }
  await mark(tab, message.attempt, { state: "taken" });
  await tell({ kind: "answer", answer });
  return { error: "" };
}

/** Limits are kept for the popup and the sites; one write at a time, pages send them often. */
function keepLimits(rows: readonly LimitRow[]): Promise<null> {
  return inOrder(async () => {
    const kept = (await chrome.storage.local.get(LIMITS_KEY))[LIMITS_KEY];
    const next = merge((kept ?? {}) as Parameters<typeof merge>[0], rows, Date.now());
    await chrome.storage.local.set({ [LIMITS_KEY]: next });
    await badge();
    return null;
  });
}

/** The tightest window on the icon, as percent left, while limits are shown. */
async function badge(): Promise<void> {
  const stored = await chrome.storage.local.get(null);
  const top = stored[SHOWN_KEY] === false ? null : tightest(keptRows(stored[LIMITS_KEY]), Date.now());
  await chrome.action.setBadgeText({ text: top === null ? "" : String(Math.round(100 - top)) });
  if (top !== null) {
    const colors = { normal: "#2f9e6a", warning: "#c98a12", critical: "#d64545" } as const;
    await chrome.action.setBadgeBackgroundColor({ color: colors[severity(top)] });
  }
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && SHOWN_KEY in changes) void badge();
});

/** The manifest, not the message, says which side a tab belongs to. */
function isPage(sender: ChromeSender): boolean {
  return PAGES.some((pattern) => sender.url?.startsWith(pattern.slice(0, -1)) === true);
}

chrome.runtime.onMessage.addListener((raw, sender, reply) => {
  const tab = sender.tab?.id;
  if (tab === undefined || (sender.frameId ?? 0) !== 0) return;
  let work: Promise<unknown>;
  if (isPage(sender)) {
    const message = pageMessage(raw);
    work = message === null ? Promise.resolve(null) : fromPage(message, sender);
  } else {
    const message = siteMessage(raw);
    work = message === null ? Promise.resolve(null) : fromSite(message, tab, sender);
  }
  void work.then((value) => { reply(value ?? null); }, () => { reply(null); });
  return true;
});

chrome.downloads.onCreated.addListener((item) => { void inOrder(() => downloading(item)); });
chrome.downloads.onChanged.addListener((change) => {
  if (change.state?.current === "complete") void inOrder(() => downloaded(change.id));
});

chrome.tabs.onRemoved.addListener((tab) => {
  void (async () => {
    const found = await jobOf(tab);
    await chrome.storage.session.remove(jobKey(tab));
    if (found === null || IDLE.includes(found.state) || found.state === "taken") return;
    await tell({ kind: "state", project: found.job.project, task: found.job.task, question: found.job.question,
      state: "closed", note: "" });
    if (found.granted && AFTER_CLICK.includes(found.state)) await deliver(found.job, "uncertain", "tab_closed");
    else if (!found.granted) await deliver(found.job, "needs_user", "tab_closed");
  })();
});

// Open AConsole pages were loaded before the companion: connect them without a reload.
chrome.runtime.onInstalled.addListener(() => {
  void (async () => {
    for (const tab of await chrome.tabs.query({ url: [...PAGES] })) {
      if (tab.id !== undefined) {
        await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["bridge.js"] })
          .catch(() => undefined);
      }
    }
  })();
});
