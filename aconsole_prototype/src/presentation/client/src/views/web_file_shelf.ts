import type { WebAttached, WebFileView } from "../contracts/web_work";
import type { WsClient } from "../transport/ws_client";
import { sizeOf } from "./web_message_parts";

const PART = 120_000;
const MAX_BYTES = 10 * 1024 * 1024;
const MAX_FILES = 10;

/** The files of the next question: chosen, pasted or dropped, and sent to the daemon at once. */
export class WebFileShelf {
  readonly root: HTMLElement;
  readonly button: HTMLButtonElement;
  readonly picker: HTMLInputElement;
  private ready: readonly WebFileView[] = [];
  private uploading = 0;

  constructor(private readonly doc: Document, private readonly client: WsClient,
    private readonly session: string, private readonly say: (text: string, failed: boolean) => void) {
    this.root = doc.createElement("ul");
    this.root.className = "web-files";
    this.root.setAttribute("aria-label", "Файлы вопроса");
    this.root.hidden = true;
    this.picker = doc.createElement("input");
    this.picker.type = "file";
    this.picker.multiple = true;
    this.picker.hidden = true;
    this.picker.setAttribute("aria-label", "Файлы к вопросу");
    this.picker.addEventListener("change", () => {
      void this.add(Array.from(this.picker.files ?? []));
      this.picker.value = "";
    });
    this.button = doc.createElement("button");
    this.button.type = "button";
    this.button.className = "web-attach";
    this.button.textContent = "Приложить файл";
    this.button.title = "Файл уйдёт на сайт как есть. Можно также вставить фото или перетащить файл в поле вопроса.";
    this.button.addEventListener("click", () => { this.picker.click(); });
  }

  /** Files pasted or dropped into ``field`` become files of the question. */
  listen(field: HTMLElement): void {
    field.addEventListener("paste", (event) => {
      const files = Array.from(event.clipboardData?.files ?? []);
      if (files.length === 0 || this.button.hidden) return;
      event.preventDefault();
      void this.add(files);
    });
    field.addEventListener("dragover", (event) => {
      if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
    });
    field.addEventListener("drop", (event) => {
      const files = Array.from(event.dataTransfer?.files ?? []);
      if (files.length === 0 || this.button.hidden) return;
      event.preventDefault();
      void this.add(files);
    });
  }

  get files(): readonly WebFileView[] {
    return this.ready;
  }

  get busy(): boolean {
    return this.uploading > 0;
  }

  /** Forget the files that went with a question; those added meanwhile stay. */
  sent(files: readonly WebFileView[]): void {
    this.ready = this.ready.filter((item) => !files.includes(item));
    this.draw();
  }

  async add(files: readonly File[]): Promise<void> {
    for (const file of files) {
      if (this.ready.length + this.uploading >= MAX_FILES) {
        this.say(`К вопросу можно приложить не больше ${MAX_FILES} файлов.`, true);
        return;
      }
      if (file.size === 0 || file.size > MAX_BYTES) {
        this.say(`«${file.name}»: файл пустой или больше 10 МБ.`, true);
        continue;
      }
      this.uploading += 1;
      this.draw();
      try {
        this.ready = [...this.ready, await this.upload(file)];
      } catch (error) {
        this.say(`«${file.name}» не добавлен: ${error instanceof Error ? error.message : String(error)}`, true);
      } finally {
        this.uploading -= 1;
        this.draw();
      }
    }
  }

  private async upload(file: File): Promise<WebFileView> {
    const upload = crypto.randomUUID();
    for (let offset = 0; offset < file.size; offset += PART) {
      const bytes = new Uint8Array(await file.slice(offset, offset + PART).arrayBuffer());
      let binary = "";
      for (let at = 0; at < bytes.length; at += 8192) binary += String.fromCharCode(...bytes.subarray(at, at + 8192));
      const answer = await this.client.request("web.attach", {
        session_id: this.session, upload_id: upload, name: file.name || "file", mime: file.type, size: file.size,
        offset, data: btoa(binary) }) as WebAttached;
      if (answer.file != null) return answer.file;
    }
    throw new Error("файл изменился во время передачи");
  }

  private draw(): void {
    const items = this.ready.map((file) => {
      const item = this.doc.createElement("li");
      const remove = this.doc.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute("aria-label", `Убрать ${file.name}`);
      remove.addEventListener("click", () => { this.sent([file]); });
      item.append(`${file.name} · ${sizeOf(file.size)}`, remove);
      return item;
    });
    if (this.uploading > 0) {
      const item = this.doc.createElement("li");
      item.textContent = "Добавляю файл…";
      items.push(item);
    }
    this.root.hidden = items.length === 0;
    this.root.replaceChildren(...items);
  }
}
