import type { WebFileView } from "../contracts/web_work";
import { messageOf } from "../store/project_state_follower";
import { sizeOf } from "./web_message_parts";

/** Files the site made with an answer; each goes into the project only when a person says where. */
export function receivedFiles(
  doc: Document, files: readonly WebFileView[], save: (file: string, path: string) => Promise<string>,
): HTMLElement {
  const list = doc.createElement("ul");
  list.className = "web-files";
  list.setAttribute("aria-label", "Файлы ответа");
  list.append(...files.map((file) => {
    const item = doc.createElement("li");
    const open = button(doc, "Сохранить в проект");
    open.addEventListener("click", () => { open.replaceWith(form(doc, file, save)); });
    item.append(`${file.name} · ${sizeOf(file.size)}`, open);
    return item;
  }));
  return list;
}

function form(
  doc: Document, file: WebFileView, save: (file: string, path: string) => Promise<string>,
): HTMLElement {
  const root = doc.createElement("form");
  const path = doc.createElement("input");
  path.value = `docs/${file.name}`;
  path.setAttribute("aria-label", "Путь в проекте");
  const submit = button(doc, "Сохранить");
  submit.type = "submit";
  const note = doc.createElement("span");
  note.setAttribute("role", "status");
  root.append(path, submit, note);
  root.addEventListener("submit", (event) => {
    event.preventDefault();
    submit.disabled = true;
    void save(file.file_id, path.value).then((done) => { root.replaceChildren(done); }, (error: unknown) => {
      note.textContent = messageOf(error);
      submit.disabled = false;
    });
  });
  return root;
}

function button(doc: Document, text: string): HTMLButtonElement {
  const made = doc.createElement("button");
  made.type = "button";
  made.textContent = text;
  return made;
}
