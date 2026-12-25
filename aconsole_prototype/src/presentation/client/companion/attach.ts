/**
 * Gives files to a site the way a person does: its own file field, a paste, or a drop.
 *
 * No site says that it took a file, so its trace is looked for: a picture made from local
 * data, or the name of the file. The next way is tried only when there is no trace: a file
 * attached twice is worse than one a person attaches.
 */
const WAIT_TICKS = 6;

type Rest = () => Promise<unknown>;

/** Whether the site shows that it has taken ``files``; ``rest`` waits about a second. */
export async function attach(field: HTMLElement, files: readonly File[], rest: Rest): Promise<boolean> {
  const before = traces(files);
  const input = fileInput(files);
  const ways: (() => void)[] = [
    () => { field.focus(); field.dispatchEvent(new ClipboardEvent("paste",
      { clipboardData: carrier(files), bubbles: true, cancelable: true })); },
    () => { for (const type of ["dragenter", "dragover", "drop"]) field.dispatchEvent(new DragEvent(type,
      { dataTransfer: carrier(files), bubbles: true, cancelable: true })); },
  ];
  if (input !== undefined) {
    ways.unshift(() => {
      input.files = carrier(files).files;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }
  for (const way of ways) {
    way();
    for (let tick = 0; tick < WAIT_TICKS; tick += 1) {
      await rest();
      if (traces(files) > before) return true;
    }
  }
  return false;
}

/** Whether an upload is still shown at the field. */
export function uploading(): boolean {
  return document.querySelector("form [role='progressbar'], main [role='progressbar']") !== null;
}

/** Decode one part as the daemon sends it. */
export function bytesOf(base64: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
}

/** Whether a file field that lists types in ``accept`` takes this file. */
export function accepts(accept: string, file: { readonly name: string; readonly type: string }): boolean {
  const kinds = accept.toLowerCase().split(",").map((item) => item.trim()).filter(Boolean);
  if (kinds.length === 0) return true;
  const name = file.name.toLowerCase();
  return kinds.some((kind) => kind === "*/*" || kind === file.type ||
    (kind.startsWith(".") && name.endsWith(kind)) || (kind.endsWith("/*") && file.type.startsWith(kind.slice(0, -1))));
}

function fileInput(files: readonly File[]): HTMLInputElement | undefined {
  return Array.from(document.querySelectorAll<HTMLInputElement>("input[type='file']")).find((input) =>
    !input.disabled && !input.webkitdirectory && (files.length === 1 || input.multiple)
    && files.every((file) => accepts(input.accept, file)));
}

function carrier(files: readonly File[]): DataTransfer {
  const data = new DataTransfer();
  for (const file of files) data.items.add(file);
  return data;
}

function traces(files: readonly File[]): number {
  let found = document.querySelectorAll("img[src^='blob:'], img[src^='data:'], [style*='blob:']").length;
  const page = document.body.innerText;
  for (const { name } of files) {
    // Long names are shortened on the sites, so their beginning is enough.
    const start = name.replace(/\.[^.]*$/, "").slice(0, 12);
    if (start === "") continue;
    found += page.split(start).length - 1;
    const quoted = CSS.escape(start);
    found += document.querySelectorAll(`[title*="${quoted}"], [aria-label*="${quoted}"], [alt*="${quoted}"]`).length;
  }
  return found;
}
