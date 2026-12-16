/**
 * The text as a rich field may show it: list markers, emphasis and heading marks become markup,
 * spaces and line breaks change. Letters, digits, signs and addresses must stay exactly.
 */
export function significant(text: string): string {
  return text.split("\n").map((line) => line.replace(/^\s*(?:\d+[.)]|[-*+•]|#{1,6}|>)\s+/, ""))
    .join("\n").replace(/\*\*|__|`/g, "").replace(/\s+/g, "");
}
/** Whether the field holds exactly ``text``, markup aside. */
export function holds(field: HTMLElement, text: string): boolean {
  return contentOf(field).trim() !== "" && significant(contentOf(field)) === significant(text);
}
/** Claude and ChatGPT make a file of a paste above a few thousand characters. */
const LONG_PASTE = 2500;
const settle = (): Promise<void> => new Promise((done) => { setTimeout(done, 350); });

export function contentOf(field: HTMLElement): string {
  return field instanceof HTMLTextAreaElement ? field.value : field.innerText;
}

/**
 * Put ``text`` into the input field the way a person's paste would.
 *
 * Returns whether the field now holds this text, markup aside. The site is never asked to send.
 */
export async function insert(field: HTMLElement, text: string, filesLongPaste = false): Promise<boolean> {
  field.focus();
  if (field instanceof HTMLTextAreaElement) {
    // Frameworks watch the native setter, not the property of the element.
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(field, text);
    field.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertFromPaste" }));
    await settle();
    return holds(field, text);
  }
  if (!filesLongPaste || text.length < LONG_PASTE) {
    select(field);
    const data = new DataTransfer();
    data.setData("text/plain", text);
    field.dispatchEvent(new ClipboardEvent("paste", { clipboardData: data, bubbles: true, cancelable: true }));
    await settle();
    if (holds(field, text)) return true;
    // Another attempt is safe only while nothing was taken: some sites turn a paste into a file.
    if (contentOf(field).trim() !== "") return false;
  }
  field.focus();
  select(field);
  document.execCommand("insertText", false, text);
  await settle();
  return holds(field, text);
}

const disabled = (button: HTMLElement): boolean =>
  button.matches(":disabled") || button.getAttribute("aria-disabled") === "true";

/** Wait a little for the send button to wake up; ``undefined`` means Enter will be used. */
export async function sendButton(button: () => HTMLElement | undefined): Promise<HTMLElement | undefined> {
  for (let wait = 0; wait < 10; wait += 1) {
    const found = button();
    if (found !== undefined && !disabled(found)) return found;
    await settle();
  }
  const found = button();
  return found !== undefined && !disabled(found) ? found : undefined;
}

/** One press of the button, or of Enter in the field when there is no button. Never repeated. */
export function press(field: HTMLElement | undefined, button: HTMLElement | undefined): void {
  if (button !== undefined) {
    button.click();
    return;
  }
  const key = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
  field?.dispatchEvent(new KeyboardEvent("keydown", key));
  field?.dispatchEvent(new KeyboardEvent("keyup", key));
}

function select(field: HTMLElement): void {
  const range = document.createRange();
  range.selectNodeContents(field);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
}
