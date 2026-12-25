import { setUiPrefs, uiPrefs, type UiPrefs } from "../store/ui_prefs";
import { segmented } from "../ui/glass";
import { applySkin, SKINS } from "../ui/skins";

/** Appearance applies to every project in this browser. */
export function appearanceView(doc: Document): HTMLElement[] {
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
    row.append(text, segmented(doc, title, choices, prefs[key],
      (value) => { setUiPrefs({ [key]: value }); }));
    return row;
  };
  return [
    field("mode", "Тема", [["dark", "Тёмная"], ["light", "Светлая"], ["system", "Как в системе"]]),
    skinRow(doc, prefs.theme),
    field("layout", "Компоновка", [["cards", "Карточки"], ["panels", "Панели"]]),
    field("density", "Плотность", [["normal", "Обычная"], ["compact", "Компактная"]]),
    field("glass", "Стекло", [["full", "Полное"], ["reduced", "Уменьшенное"]],
      "В уменьшенном режиме фон панелей становится непрозрачным."),
    field("motion", "Анимации", [["system", "Системные"], ["reduced", "Уменьшенные"]]),
    field("cliInterface", "Интерфейс CLI", [["unified", "Единый"], ["native", "Штатный"]],
      "Выбор диалога или терминала действует со следующего запуска агента."),
  ];
}

function skinRow(doc: Document, chosen: UiPrefs["theme"]): HTMLElement {
  const box = doc.createElement("section");
  box.className = "skin-picker";
  const heading = doc.createElement("strong");
  heading.textContent = "Скин";
  const hint = doc.createElement("p");
  hint.textContent = "Выбор сохраняется для всех проектов в этом браузере.";
  const group = doc.createElement("div");
  group.className = "skin-swatches";
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "Скин");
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
    button.addEventListener("click", () => { choose(skin.id); setUiPrefs({ theme: skin.id }); });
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
