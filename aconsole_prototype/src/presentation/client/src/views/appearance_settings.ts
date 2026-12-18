import { setUiPrefs, uiPrefs, type UiPrefs } from "../store/ui_prefs";
import { segmented } from "../ui/glass";

const ROWS: readonly {
  readonly key: keyof UiPrefs;
  readonly label: string;
  readonly hint: string;
  readonly options: readonly (readonly [string, string])[];
}[] = [
  { key: "layout", label: "Компоновка", hint: "Карточки — каждая область на своей стеклянной карточке; панели — области встык.",
    options: [["cards", "Карточки"], ["panels", "Панели"]] },
  { key: "density", label: "Плотность", hint: "Компактная уменьшает отступы в списках и карточках.",
    options: [["normal", "Обычная"], ["compact", "Компактная"]] },
  { key: "glass", label: "Стекло", hint: "Уменьшенное — плотные поверхности без размытия фона.",
    options: [["full", "Полное"], ["reduced", "Уменьшенное"]] },
  { key: "motion", label: "Анимации", hint: "Системные — как в настройках системы; уменьшенные — без перемещений.",
    options: [["system", "Системные"], ["reduced", "Уменьшенные"]] },
];

/** Settings → Appearance: one choice for every project of this browser. */
export function appearanceView(doc: Document): HTMLElement[] {
  const prefs = uiPrefs();
  const intro = doc.createElement("p");
  intro.className = "settings-hint";
  intro.textContent = "Внешний вид действует во всех проектах этого браузера и сохраняется между перезапусками.";
  return [intro, ...ROWS.map((row) => {
    const box = doc.createElement("div");
    box.className = "settings-field settings-appearance";
    const text = doc.createElement("span");
    text.className = "settings-field-text";
    const name = doc.createElement("strong");
    name.textContent = row.label;
    const hint = doc.createElement("small");
    hint.textContent = row.hint;
    text.append(name, hint);
    box.append(text, segmented(doc, row.label, row.options, prefs[row.key],
      (value) => { setUiPrefs({ [row.key]: value }); }));
    return box;
  })];
}

/** The settings of an empty window: only Appearance needs no project. */
export class AppSettingsDialog {
  private readonly dialog: HTMLDialogElement;
  private readonly body: HTMLElement;

  constructor(private readonly doc: Document, host: HTMLElement) {
    this.dialog = doc.createElement("dialog");
    this.dialog.className = "settings-dialog glass-dialog";
    this.dialog.setAttribute("aria-label", "Настройки");
    const head = doc.createElement("header");
    head.className = "settings-head";
    const title = doc.createElement("h2");
    title.textContent = "Настройки · Внешний вид";
    const close = doc.createElement("button");
    close.type = "button";
    close.className = "settings-close";
    close.textContent = "✕";
    close.setAttribute("aria-label", "Закрыть настройки");
    close.addEventListener("click", () => { this.dialog.close(); });
    head.append(title, close);
    this.body = doc.createElement("div");
    this.body.className = "settings-body";
    const note = doc.createElement("p");
    note.className = "settings-status";
    note.textContent = "Настройки агентов, разрешений и проекта доступны, когда проект открыт.";
    this.dialog.append(head, this.body, note);
    this.dialog.addEventListener("click", (event) => { if (event.target === this.dialog) this.dialog.close(); });
    host.append(this.dialog);
  }

  open(): void {
    this.body.replaceChildren(...appearanceView(this.doc));
    if (!this.dialog.open) this.dialog.showModal();
  }
}
