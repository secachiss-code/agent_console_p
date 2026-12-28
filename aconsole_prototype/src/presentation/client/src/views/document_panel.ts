import { sessionKey } from "../store/session_work";
import { renderSafeMarkdown } from "./concept_view";
import type { WorkspaceKey } from "./shell_view";

/** One editable Markdown draft per session, kept in this browser. */
export class DocumentPanel {
  constructor(host: HTMLElement, workspace: WorkspaceKey) {
    const doc = host.ownerDocument;
    const key = sessionKey(workspace.projectId, workspace.sessionId, "document");
    const toolbar = doc.createElement("header");
    toolbar.className = "document-toolbar";
    const title = doc.createElement("strong");
    title.textContent = "Документ";
    const status = doc.createElement("span");
    status.setAttribute("role", "status");
    const edit = doc.createElement("textarea");
    edit.className = "document-editor";
    edit.setAttribute("aria-label", "Текст документа");
    edit.placeholder = "Начните писать в Markdown…";
    const preview = doc.createElement("article");
    preview.className = "document-preview";
    preview.hidden = true;
    const toggle = doc.createElement("button");
    toggle.type = "button";
    toggle.textContent = "Просмотр";
    toggle.addEventListener("click", () => {
      const reading = preview.hidden;
      if (reading) renderSafeMarkdown(edit.value, preview);
      preview.hidden = !reading;
      edit.hidden = reading;
      toggle.textContent = reading ? "Редактировать" : "Просмотр";
      if (!reading) edit.focus();
    });
    const download = doc.createElement("button");
    download.type = "button";
    download.textContent = "Скачать .md";
    download.addEventListener("click", () => {
      const link = doc.createElement("a");
      link.href = URL.createObjectURL(new Blob([edit.value], { type: "text/markdown;charset=utf-8" }));
      link.download = "document.md";
      link.click();
      setTimeout(() => { URL.revokeObjectURL(link.href); }, 1000);
    });
    try {
      edit.value = localStorage.getItem(key) ?? "";
      status.textContent = "Черновик в этом браузере";
    } catch {
      status.textContent = "Хранилище недоступно. Скачайте документ перед выходом.";
    }
    edit.addEventListener("input", () => {
      try {
        localStorage.setItem(key, edit.value);
        status.textContent = "Сохранено в этом браузере";
      } catch {
        status.textContent = "Не удалось сохранить. Скачайте документ перед выходом.";
      }
    });
    toolbar.append(title, status, toggle, download);
    host.replaceChildren(toolbar, edit, preview);
  }
}
