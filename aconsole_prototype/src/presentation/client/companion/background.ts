import type { Answer, FromPage, FromSite, Job, JobState, TabJob, ToPage, ToSite } from "./messages";

/**
 * Keeps which tab works on which task, and answers until AConsole has saved them.
 * The browser may stop this worker at any moment, so nothing lives only in memory.
 */
const manifest = chrome.runtime.getManifest();
const PAGES = manifest.content_scripts[0]?.matches ?? [];
const KEPT_MS = 14 * 24 * 3600 * 1000;
const IDLE: readonly JobState[] = ["saved", "refused", "blocked"];

const jobKey = (tab: number): string => `job:${tab}`;

async function jobOf(tab: number): Promise<TabJob | null> {
  const key = jobKey(tab);
  return ((await chrome.storage.session.get(key))[key] as TabJob | undefined) ?? null;
}

async function tell(message: ToPage): Promise<void> {
  for (const tab of await chrome.tabs.query({ url: [...PAGES] })) {
    // A page that is still loading asks for everything itself with "hello".
    if (tab.id !== undefined) await chrome.tabs.sendMessage(tab.id, message).catch(() => undefined);
  }
}

async function jobs(): Promise<(readonly [number, TabJob])[]> {
  return Object.entries(await chrome.storage.session.get(null))
    .filter(([key]) => key.startsWith("job:")).map(([key, value]) => [Number(key.slice(4)), value as TabJob]);
}

/** News of a conversation that the tab has left already are dropped. */
async function mark(tab: number, task: string, state: JobState, base?: string): Promise<void> {
  const found = await jobOf(tab);
  if (found === null || found.job.task !== task) return;
  await chrome.storage.session.set({
    [jobKey(tab)]: { job: found.job, state, base: base ?? found.base } satisfies TabJob,
  });
  await tell({ kind: "state", project: found.job.project, task, state });
}

/**
 * Give a question to the tab of its conversation, or to a tab of the same site that is done,
 * or to a new one. So a site has one tab, however many questions there are.
 */
async function handOver(job: Job, sender: ChromeSender): Promise<void> {
  const found: TabJob = { job, state: "waiting", base: "" };
  const known = await jobs();
  const same = known.find(([, item]) => item.job.task === job.task);
  const tab = same?.[0]
    ?? known.find(([, item]) => item.job.provider === job.provider && IDLE.includes(item.state))?.[0];
  if (tab !== undefined) {
    await chrome.storage.session.set({ [jobKey(tab)]: found });
    await tell({ kind: "state", project: job.project, task: job.task, state: "waiting" });
    const taken = same === undefined ? false
      : await chrome.tabs.sendMessage(tab, { kind: "next", found } satisfies ToSite).catch(() => false);
    await chrome.tabs.update(tab, taken === true ? { active: true } : { active: true, url: job.url });
    return;
  }
  const opened = await chrome.tabs.create({
    url: job.url, active: true, windowId: sender.tab?.windowId,
    index: sender.tab === undefined ? undefined : sender.tab.index + 1,
  });
  if (opened.id === undefined) return;
  await chrome.storage.session.set({ [jobKey(opened.id)]: found });
  await tell({ kind: "state", project: job.project, task: job.task, state: "waiting" });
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

/** The folder holds newer files: read them, but never in a loop or under a task at work. */
async function refresh(version: string): Promise<void> {
  if (version === "" || version === manifest.version_name) return;
  if ((await chrome.storage.local.get("tried"))["tried"] === version) return;
  if ((await jobs()).some(([, item]) => !IDLE.includes(item.state))) return;
  await chrome.storage.local.set({ tried: version });
  chrome.runtime.reload();
}

async function fromPage(message: FromPage, sender: ChromeSender): Promise<void> {
  if (message.kind === "hello") {
    const page = sender.tab?.id;
    if (page === undefined) return;
    await chrome.tabs.sendMessage(page, { kind: "ready", version: manifest.version_name } satisfies ToPage);
    for (const answer of await answers()) {
      await chrome.tabs.sendMessage(page, { kind: "answer", answer } satisfies ToPage);
    }
    for (const [, { job, state }] of await jobs()) {
      await chrome.tabs.sendMessage(page,
        { kind: "state", project: job.project, task: job.task, state } satisfies ToPage);
    }
    await refresh(message.version);
  } else if (message.kind === "send") {
    await handOver(message.job, sender);
  } else {
    // A refused answer stays: it may be the only copy.
    if (message.error === "") await chrome.storage.local.remove(`answer:${message.id}`);
    for (const [tab, { job, state }] of await jobs()) {
      if (job.task !== message.task || (state !== "taken" && state !== "refused")) continue;
      await mark(tab, job.task, message.error === "" ? "saved" : "refused");
      await chrome.tabs.sendMessage(tab, { kind: "result", task: job.task, error: message.error } satisfies ToSite)
        .catch(() => undefined);
      // A person who still looks at the site is taken back to the saved answer.
      if (message.error === "" && job.send && sender.tab?.id !== undefined
        && (await chrome.tabs.get(tab)).active) await chrome.tabs.update(sender.tab.id, { active: true });
    }
  }
}

async function fromSite(message: FromSite, tab: number): Promise<unknown> {
  if (message.kind === "job") return jobOf(tab);
  if (message.kind === "state") return mark(tab, message.task, message.state, message.base);
  const found = await jobOf(tab);
  if (found === null || found.job.task !== message.task) return undefined;
  const answer: Answer = {
    id: crypto.randomUUID(), reply: message.reply, project: found.job.project, task: message.task,
    text: message.text, sessionUrl: message.sessionUrl, takenAt: Date.now(),
  };
  await chrome.storage.local.set({ [`answer:${answer.id}`]: answer });
  await mark(tab, message.task, "taken");
  await tell({ kind: "answer", answer });
  return undefined;
}

/** The manifest, not the message, says which side a tab belongs to. */
function isPage(sender: ChromeSender): boolean {
  return PAGES.some((pattern) => sender.url?.startsWith(pattern.slice(0, -1)) === true);
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  const tab = sender.tab?.id;
  if (tab === undefined) return;
  const work = isPage(sender) ? fromPage(message as FromPage, sender) : fromSite(message as FromSite, tab);
  void work.then((value) => { reply(value ?? null); }, () => { reply(null); });
  return true;
});

chrome.tabs.onRemoved.addListener((tab) => {
  void (async () => {
    const found = await jobOf(tab);
    if (found !== null && !IDLE.includes(found.state) && found.state !== "taken") await mark(tab, found.job.task, "closed");
    await chrome.storage.session.remove(jobKey(tab));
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
