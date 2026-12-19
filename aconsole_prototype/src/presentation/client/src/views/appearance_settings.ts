import { setUiPrefs, uiPrefs, type UiPrefs } from "../store/ui_prefs";
import { segmented } from "../ui/glass";
import { SKINS } from "../ui/skins";

const ROWS: readonly {
  readonly key: keyof UiPrefs;
  readonly label: string;
  readonly hint: string;
  readonly options: readonly (readonly [string, string])[];
}[] = [
  { key: "cliInterface", label: "Интерфейс CLI", hint: "Единый диалог AConsole или штатный терминал. Применяется при следующем запуске агента.",
    options: [["unified", "Единый"], ["native", "Штатный"]] },
  { key: "mode", label: "Тема", hint: "Тёмная или светлая; «как в системе» следует настройке системы.",
    options: [["dark", "Тёмная"], ["light", "Светлая"], ["system", "Как в системе"]] },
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
  return [intro, skinRow(doc, prefs.theme), ...ROWS.map((row) => {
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

/** «Скин»: a radio group of swatches, each in the skin's two accents. */
function skinRow(doc: Document, chosen: UiPrefs["theme"]): HTMLElement {
  const box = doc.createElement("div");
  box.className = "settings-field settings-appearance";
  const text = doc.createElement("span");
  text.className = "settings-field-text";
  const name = doc.createElement("strong");
  name.textContent = "Скин";
  const hint = doc.createElement("small");
  hint.textContent = "Палитра интерфейса и консоли; у каждого скина есть тёмный и светлый вариант.";
  text.append(name, hint);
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
    const dot = doc.createElement("span");
    dot.className = "skin-swatch-dot";
    dot.setAttribute("aria-hidden", "true");
    dot.style.background = `linear-gradient(135deg, ${skin.swatch[0]} 45%, ${skin.swatch[1]} 55%)`;
    const label = doc.createElement("span");
    label.textContent = skin.label;
    button.append(dot, label);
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
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1
      : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (at === -1 || step === 0) return;
    event.preventDefault();
    const next = buttons[(at + step + buttons.length) % buttons.length];
    next?.focus();
    next?.click();
  });
  group.append(...buttons);
  choose(chosen);
  box.append(text, group);
  return box;
}
