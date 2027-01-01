import { setUiPrefs, uiPrefs, type UiPrefs } from "../store/ui_prefs";
import { segmented } from "../ui/glass";
import { applySkin, SKINS } from "../ui/skins";

/** Appearance applies to every project in this browser. */
export function appearanceView(doc: Document, restore?: () => void, changed?: (key: keyof UiPrefs) => void): HTMLElement[] {
  const prefs = uiPrefs();
  const field = <K extends keyof UiPrefs>(
    key: K, title: string, choices: readonly (readonly [UiPrefs[K], string])[], hint?: string,
  ): HTMLElement => {
    const row = doc.createElement("div");
    row.className = "settings-field settings-appearance";
    const text = doc.createElement("span");
    text.className = "settings-field-text";
    const label = doc.createElement("strong");
    label.textContent = title;
    text.append(label);
    if (hint) {
      const description = doc.createElement("small");
      description.textContent = hint;
      text.append(description);
    }
    const control = segmented(doc, title, choices, prefs[key],
      (value) => { if (uiPrefs()[key] !== value) changed?.(key); setUiPrefs({ [key]: value }); });
    control.dataset.pref = key;
    row.append(text, control);
    return row;
  };
  const material = doc.createElement("section");
  material.className = "skin-picker material-picker";
  const heading = doc.createElement("strong");
  heading.textContent = "Дизайн";
  const group = doc.createElement("div");
  group.className = "material-options";
  group.dataset.pref = "glass";
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "Дизайн");
  for (const [value, label, description] of [
    ["full", "Стекло", "Цвет фона виден сквозь панели."],
    ["reduced", "Матовый", "Сплошные поверхности и чёткие границы."],
  ] as const) {
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "material-option";
    button.dataset.value = value;
    button.setAttribute("role", "radio");
    const preview = doc.createElement("span");
    preview.className = `material-preview material-preview-${value}`;
    preview.setAttribute("aria-hidden", "true");
    const name = doc.createElement("strong"); name.textContent = label;
    const detail = doc.createElement("small"); detail.textContent = description;
    const check = doc.createElement("span"); check.className = "material-check"; check.textContent = "✓"; check.setAttribute("aria-hidden", "true");
    button.append(preview, name, detail, check);
    button.addEventListener("click", () => { if (uiPrefs().glass !== value) changed?.("glass"); setUiPrefs({ glass: value }); });
    group.append(button);
  }
  group.addEventListener("keydown", (event) => {
    if (!["ArrowRight", "ArrowLeft", "ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const buttons = Array.from(group.querySelectorAll<HTMLButtonElement>("button"));
    const index = buttons.indexOf(doc.activeElement as HTMLButtonElement);
    if (index < 0) return;
    event.preventDefault();
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : -1;
    const next = event.key === "Home" ? buttons[0] : event.key === "End" ? buttons[buttons.length - 1]
      : buttons[(index + step + buttons.length) % buttons.length];
    next?.focus(); next?.click();
  });
  const reason = doc.createElement("p");
  reason.dataset.transparencyReason = "";
  reason.setAttribute("role", "status");
  material.append(heading, group, reason);
  const note = doc.createElement("p"); note.className = "settings-hint";
  note.textContent = "Изменения сразу видны во всех проектах этого браузера";
  const actions = doc.createElement("div"); actions.className = "appearance-actions";
  const reset = doc.createElement("button"); reset.type = "button"; reset.textContent = "Вернуть исходный вид";
  reset.dataset.action = "restore-appearance";
  reset.addEventListener("click", () => { restore?.(); });
  const close = doc.createElement("button"); close.type = "button"; close.textContent = "Закрыть";
  close.addEventListener("click", () => { close.closest<HTMLDialogElement>("dialog")?.close(); });
  actions.append(reset, close);
  const rows = [
    material, skinRow(doc, prefs.theme, changed),
    field("mode", "Режим", [["light", "Светлый"], ["dark", "Тёмный"], ["system", "Как в системе"]]),
    field("layout", "Компоновка", [["cards", "Карточки"], ["panels", "Панели"]]),
    field("density", "Плотность", [["normal", "Обычная"], ["compact", "Компактная"]]),
    field("motion", "Анимации", [["system", "Системные"], ["reduced", "Уменьшенные"]]),
    field("cliInterface", "Интерфейс CLI", [["unified", "Единый"], ["native", "Штатный"]],
      "Выбор диалога или терминала действует со следующего запуска агента."), note, actions,
  ];
  for (const row of rows) syncAppearance(row, prefs);
  return rows;

}

function skinRow(doc: Document, chosen: UiPrefs["theme"], changed?: (key: keyof UiPrefs) => void): HTMLElement {
  const box = doc.createElement("section");
  box.className = "skin-picker";
  const heading = doc.createElement("strong");
  heading.textContent = "Цветовая схема";
  const hint = doc.createElement("p");
  hint.textContent = "Выбор сохраняется для всех проектов в этом браузере.";
  const group = doc.createElement("div");
  group.className = "skin-swatches";
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "Цветовая схема");
  group.dataset.pref = "theme";
  const buttons = SKINS.map((skin) => {
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "skin-swatch";
    button.setAttribute("role", "radio");
    button.dataset.value = skin.id;
    const preview = doc.createElement("span");
    preview.className = "skin-preview";
    preview.setAttribute("aria-hidden", "true");
    applySkin(preview, skin);
    const sidebar = doc.createElement("span");
    sidebar.className = "skin-preview-sidebar";
    const console = doc.createElement("span");
    console.className = "skin-preview-console";
    preview.append(sidebar, console);
    const label = doc.createElement("span");
    label.className = "skin-label";
    label.textContent = skin.label;
    const check = doc.createElement("span");
    check.className = "skin-check";
    check.setAttribute("aria-hidden", "true");
    check.textContent = "✓";
    label.append(check);
    button.append(preview, label);
    button.addEventListener("click", () => { choose(skin.id); if (uiPrefs().theme !== skin.id) changed?.("theme"); setUiPrefs({ theme: skin.id }); });
    return button;
  });
  const choose = (id: UiPrefs["theme"]): void => {
    for (const button of buttons) {
      const on = button.dataset.value === id;
      button.setAttribute("aria-checked", String(on));
      button.tabIndex = on ? 0 : -1;
    }
  };
  group.addEventListener("keydown", (event) => {
    const at = buttons.findIndex((button) => button === doc.activeElement);
    if (at < 0) return;
    const columns = getComputedStyle(group).gridTemplateColumns.split(" ").length;
    const steps: Record<string, number> = {
      ArrowRight: 1, ArrowLeft: -1, ArrowDown: columns, ArrowUp: -columns,
      Home: -at, End: buttons.length - 1 - at,
    };
    const step = steps[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const next = buttons[(at + step + buttons.length) % buttons.length];
    next?.focus();
    next?.click();
  });
  group.append(...buttons);
  choose(chosen);
  box.append(heading, hint, group);
  return box;
}

/** Update existing controls without replacing the focused element. */
export function syncAppearance(root: HTMLElement, prefs: UiPrefs): void {
  const groups = root.matches("[data-pref]") ? [root] : Array.from(root.querySelectorAll<HTMLElement>("[data-pref]"));
  for (const group of groups) {
    const key = group.dataset.pref as keyof UiPrefs;
    for (const button of Array.from(group.querySelectorAll<HTMLButtonElement>("button[data-value]"))) {
      const selected = button.dataset.value === prefs[key];
      button.setAttribute("aria-checked", String(selected));
      button.tabIndex = selected ? 0 : -1;
    }
  }
}
