import { significant } from "./insert";

/**
 * Where each site keeps its input field and its answers.
 *
 * Selectors are tried in order, the first that matches a visible element wins; the general
 * ones at the end survive most redesigns. When a site changes, this file is the only place
 * to correct.
 */
export interface SiteRules {
  readonly input: readonly string[];
  readonly answer: readonly string[];
  /**
   * Questions of the person in the conversation. When a site renames them, ``echoes`` finds the
   * text of the question without these selectors.
   */
  readonly outgoing: readonly string[];
  /** The button that sends; without a match the Enter key is used. */
  readonly send: readonly string[];
  /** The site makes a file of a long paste, so long texts are typed. */
  readonly filesLongPaste?: boolean;
  /** A visible one means that the site is still writing. */
  readonly stop: readonly string[];
}

const INPUT = ["main [contenteditable='true'][role='textbox']", "[contenteditable='true'][role='textbox']",
  "textarea:not([readonly])", "[contenteditable='true']"];
const STOP = ["button[aria-label*='stop' i]", "button[aria-label*='останов' i]", "button[data-testid*='stop' i]"];

const RULES: Readonly<Record<string, SiteRules>> = {
  gemini: {
    outgoing: ["user-query .query-text", "user-query"],
    input: ["rich-textarea .ql-editor[contenteditable='true']", ...INPUT],
    answer: ["deep-research-immersive-panel message-content", "immersive-panel message-content",
      "model-response message-content", "message-content", ".model-response-text"],
    send: ["button.send-button:not(.stop)", "button[aria-label='Send message']", "button[aria-label='Отправить сообщение']"],
    stop: ["button.send-button.stop", ...STOP],
  },
  kimi: {
    outgoing: [".segment-user .user-content", ".chat-content-item-user"],
    input: [".chat-input-editor[contenteditable='true']", ...INPUT],
    answer: [".segment-assistant .markdown", ".chat-content-item-assistant .markdown", ".markdown"],
    send: [".send-button-container:not(.disabled):not(.stop)"],
    stop: [".send-button-container.stop", ...STOP],
  },
  perplexity: {
    outgoing: ["[class*='group/query']", "h1.group\\/query"],
    input: ["#ask-input", ...INPUT],
    answer: ["[id^='markdown-content']", "main .prose"],
    send: ["button[data-testid='submit-button']", "button[aria-label='Submit']"],
    stop: STOP,
  },
  deepseek: {
    outgoing: [".ds-message[data-role='user']"],
    input: ["textarea#chat-input", "textarea[placeholder*='DeepSeek']", ...INPUT],
    answer: [".ds-message .ds-markdown", ".ds-markdown"],
    send: [],
    stop: STOP,
  },
  zai: {
    outgoing: [".chat-user .user-message", ".chat-user"],
    input: ["textarea#chat-input", ...INPUT],
    answer: [".chat-assistant .markdown-prose", ".chat-assistant", ".markdown-prose"],
    send: ["#send-message-button"],
    stop: STOP,
  },
  chatgpt: {
    outgoing: ["[data-message-author-role='user']"],
    input: ["#prompt-textarea[contenteditable='true']", ...INPUT],
    answer: ["[data-message-author-role='assistant'] .markdown", "[data-message-author-role='assistant']"],
    send: ["button[data-testid='send-button']", "#composer-submit-button:not([data-testid='stop-button'])"],
    stop: STOP,
    filesLongPaste: true,
  },
  claude: {
    outgoing: ["[data-testid='user-message']"],
    input: ["[data-testid='chat-input'][contenteditable='true']", ".ProseMirror[contenteditable='true']", ...INPUT],
    answer: [".font-claude-response", ".font-claude-message"],
    send: ["button[aria-label='Send message']", "button[aria-label='Отправить сообщение']"],
    stop: ["[data-is-streaming='true']", ...STOP],
    filesLongPaste: true,
  },
};

export function rulesOf(provider: string): SiteRules {
  return RULES[provider] ?? { input: INPUT, send: [], answer: ["main .markdown", "main .prose"], outgoing: [], stop: STOP };
}

export function shown(element: Element): boolean {
  const box = element.getBoundingClientRect();
  return box.width > 0 && box.height > 0 && getComputedStyle(element).visibility !== "hidden";
}

/** Visible matches of the first selector that has any, without those inside another match. */
export function matches(selectors: readonly string[]): HTMLElement[] {
  for (const selector of selectors) {
    const all = Array.from(document.querySelectorAll<HTMLElement>(selector)).filter(shown);
    if (all.length > 0) return all.filter((item) => !all.some((other) => other !== item && other.contains(item)));
  }
  return [];
}

/** Places that repeat a question without it being sent: fields, menus, suggestions, lists of chats. */
const ELSEWHERE = "textarea, input, [contenteditable='true'], nav, aside, a, button, [role='navigation'], "
  + "[role='listbox'], [role='option'], [role='menu'], [role='dialog'], script, style";

/** Elements of the page that show exactly this question, whatever the site calls them. */
export function echoes(prompt: string, answers: readonly string[]): HTMLElement[] {
  const wanted = significant(prompt);
  const found: HTMLElement[] = [];
  const visit = (element: HTMLElement): void => {
    if (element.matches(ELSEWHERE) || answers.some((selector) => element.matches(selector))) return;
    const text = significant(element.innerText);
    if (!text.includes(wanted)) return;
    // A wrapper around a link or a menu repeats its text: there the place itself decides.
    const borrowed = (): boolean => Array.from(element.querySelectorAll<HTMLElement>(ELSEWHERE))
      .some((item) => significant(item.innerText).includes(wanted));
    if (text === wanted && shown(element) && !borrowed()) {
      found.push(element);
      return;
    }
    for (const child of Array.from(element.children)) if (child instanceof HTMLElement) visit(child);
  };
  if (wanted !== "") visit(document.body);
  return found;
}
