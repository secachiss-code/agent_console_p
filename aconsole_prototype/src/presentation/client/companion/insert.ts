/** Rich fields turn "1." and "**" into real lists and bold text, so only letters can be compared. */
const letters = (text: string): string => text.replace(/[^\p{L}]/gu, "");
const holds = (field: HTMLElement, text: string): boolean =>
  contentOf(field).trim() !== "" && letters(contentOf(field)) === letters(text);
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

/** Press ``button()`` or Enter, once; returns whether the field was emptied by the site. */
export async function send(field: () => HTMLElement | undefined, button: () => HTMLElement | undefined): Promise<boolean> {
  // The button wakes up a little after the text has come.
  for (let wait = 0; wait < 10; wait += 1) {
    const found = button();
    if (found !== undefined && !disabled(found)) break;
    await settle();
  }
  const found = button();
  if (found !== undefined && !disabled(found)) found.click();
  else {
    const key = { key: "Enter", code: "Enter", keyCode: 13, which: 13, bubbles: true, cancelable: true };
    field()?.dispatchEvent(new KeyboardEvent("keydown", key));
    field()?.dispatchEvent(new KeyboardEvent("keyup", key));
  }
  for (let wait = 0; wait < 10; wait += 1) {
    await settle();
    const left = field();
    if (left === undefined || contentOf(left).trim() === "") return true;
  }
  return false;
}

function select(field: HTMLElement): void {
  const range = document.createRange();
  range.selectNodeContents(field);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
}
