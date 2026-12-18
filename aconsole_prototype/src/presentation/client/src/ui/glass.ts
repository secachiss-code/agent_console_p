/**
 * Liquid Glass components on plain DOM: a two-state switch, a segmented
 * control with a moving glass thumb, and a tray of actions behind a handle.
 */

export type SwitchState =
  | "off" | "starting" | "on" | "waiting" | "busy" | "stopping" | "error" | "offline";

const SWITCH_TEXT: Readonly<Record<SwitchState, string>> = {
  off: "Остановлен",
  starting: "Запускается…",
  on: "Запущен",
  waiting: "Ожидает ввода",
  busy: "Обрабатывает запрос",
  stopping: "Останавливается…",
  error: "Ошибка",
  offline: "Нет соединения",
};

/** States in which the thumb stands on the right. */
const ON_STATES = new Set<SwitchState>(["on", "waiting", "busy", "stopping"]);

/** A capsule switch: role="switch", the thumb follows the state the server confirmed. */
export class GlassSwitch {
  readonly element: HTMLButtonElement;
  private readonly text: HTMLElement;
  private stateValue: SwitchState = "off";

  constructor(doc: Document, label: string, className = "") {
    this.element = doc.createElement("button");
    this.element.type = "button";
    this.element.className = `glass-switch ${className}`.trim();
    this.element.setAttribute("role", "switch");
    this.element.setAttribute("aria-label", label);
    const track = doc.createElement("span");
    track.className = "glass-switch-track";
    track.setAttribute("aria-hidden", "true");
    const thumb = doc.createElement("span");
    thumb.className = "glass-switch-thumb";
    track.append(thumb);
    this.text = doc.createElement("span");
    this.text.className = "glass-switch-text";
    this.element.append(this.text, track);
    this.set("off");
  }

  get state(): SwitchState {
    return this.stateValue;
  }

  /** ``detail`` explains an error or a blocked state in the tooltip. */
  set(state: SwitchState, detail = "", disabled = false): void {
    this.stateValue = state;
    const on = ON_STATES.has(state);
    this.element.dataset.state = state;
    this.element.setAttribute("aria-checked", String(on));
    const pending = state === "starting" || state === "stopping";
    this.element.setAttribute("aria-busy", String(pending));
    this.element.disabled = disabled || pending || state === "offline";
    this.text.textContent = SWITCH_TEXT[state];
    this.element.title = detail ? `${SWITCH_TEXT[state]}: ${detail}` : SWITCH_TEXT[state];
  }
}

/**
 * Put a glass thumb under the selected button of ``group`` and move it when
 * the selection changes. Buttons mark the selection with aria-pressed,
 * aria-checked or aria-current.
 */
export function attachSegmentThumb(group: HTMLElement): () => void {
  const doc = group.ownerDocument;
  // Unit tests draw views on a minimal fake DOM; the thumb is decoration only.
  if (doc === null || group.classList === undefined || typeof group.prepend !== "function") return () => {};
  group.classList.add("segmented");
  const thumb = doc.createElement("span");
  thumb.className = "segmented-thumb";
  thumb.setAttribute("aria-hidden", "true");
  group.prepend(thumb);
  const place = (): void => {
    const chosen = group.querySelector<HTMLElement>(
      ":scope > [aria-pressed='true'], :scope > [aria-checked='true'], :scope > [aria-current='true']");
    if (chosen === null || chosen.offsetWidth === 0) {
      thumb.dataset.visible = "false";
      return;
    }
    thumb.dataset.visible = "true";
    thumb.style.transform = `translate(${chosen.offsetLeft}px, ${chosen.offsetTop}px)`;
    thumb.style.width = `${chosen.offsetWidth}px`;
    thumb.style.height = `${chosen.offsetHeight}px`;
  };
  const watch = typeof MutationObserver === "function" ? new MutationObserver(place) : null;
  watch?.observe(group, {
    subtree: true, childList: true, attributes: true,
    attributeFilter: ["aria-pressed", "aria-checked", "aria-current", "hidden", "disabled"],
  });
  const sizes = typeof ResizeObserver === "function" ? new ResizeObserver(place) : null;
  sizes?.observe(group);
  place();
  return () => { watch?.disconnect(); sizes?.disconnect(); thumb.remove(); };
}

/** A radio group drawn as one capsule of segments. */
export function segmented<T extends string>(
  doc: Document, label: string, options: readonly (readonly [T, string])[], value: T,
  change: (value: T) => void,
): HTMLElement {
  const group = doc.createElement("div");
  group.className = "segmented-control";
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", label);
  const buttons = options.map(([id, text]) => {
    const button = doc.createElement("button");
    button.type = "button";
    button.className = "segmented-item";
    button.setAttribute("role", "radio");
    button.dataset.value = id;
    button.textContent = text;
    button.addEventListener("click", () => { choose(id, true); });
    return button;
  });
  const choose = (id: T, notify: boolean): void => {
    for (const button of buttons) {
      const on = button.dataset.value === id;
      button.setAttribute("aria-checked", String(on));
      button.tabIndex = on ? 0 : -1;
    }
    if (notify) change(id);
  };
  group.addEventListener("keydown", (event) => {
    const at = buttons.findIndex((button) => button === doc.activeElement);
    if (at === -1) return;
    const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1
      : event.key === "ArrowLeft" || event.key === "ArrowUp" ? -1 : 0;
    if (step === 0) return;
    event.preventDefault();
    const next = buttons[(at + step + buttons.length) % buttons.length];
    if (next === undefined) return;
    next.focus();
    choose(next.dataset.value as T, true);
  });
  group.append(...buttons);
  choose(value, false);
  attachSegmentThumb(group);
  return group;
}

let trays = 0;

/**
 * A tray of actions that slides out of a glass handle: a click on the handle,
 * a drag of it to the left, or Enter / Space opens it; Escape closes it.
 */
export class ActionTray {
  readonly element: HTMLElement;
  readonly handle: HTMLButtonElement;
  readonly panel: HTMLElement;

  constructor(doc: Document, label: string) {
    this.element = doc.createElement("div");
    this.element.className = "action-tray";
    this.element.dataset.open = "false";
    this.panel = doc.createElement("div");
    this.panel.className = "action-tray-panel";
    this.panel.id = `action-tray-${++trays}`;
    this.panel.setAttribute("role", "group");
    this.panel.setAttribute("aria-label", label);
    this.panel.hidden = true;
    this.handle = doc.createElement("button");
    this.handle.type = "button";
    this.handle.className = "action-tray-handle";
    this.handle.setAttribute("aria-label", label);
    this.handle.setAttribute("aria-controls", this.panel.id);
    this.handle.setAttribute("aria-expanded", "false");
    this.handle.title = label;
    let startX: number | null = null;
    let dragged = false;
    this.handle.addEventListener("pointerdown", (event) => {
      startX = event.clientX;
      dragged = false;
    });
    this.handle.addEventListener("pointermove", (event) => {
      if (startX === null) return;
      const dx = event.clientX - startX;
      if (Math.abs(dx) < 12) return;
      dragged = true;
      this.toggle(dx < 0);
      startX = null;
    });
    this.handle.addEventListener("pointerup", () => { startX = null; });
    this.handle.addEventListener("click", () => {
      if (dragged) { dragged = false; return; }
      this.toggle();
    });
    this.element.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !this.open) return;
      event.stopPropagation();
      this.toggle(false);
      this.handle.focus();
    });
    this.element.append(this.panel, this.handle);
  }

  get open(): boolean {
    return this.element.dataset.open === "true";
  }

  toggle(open = !this.open): void {
    this.element.dataset.open = String(open);
    this.handle.setAttribute("aria-expanded", String(open));
    this.panel.hidden = !open;
  }

  add(text: string, act: () => void, className = "", key = ""): HTMLButtonElement {
    const button = this.panel.ownerDocument.createElement("button");
    button.type = "button";
    button.className = `action-tray-item ${className}`.trim();
    button.textContent = text;
    if (key) button.dataset["key"] = key;
    button.addEventListener("click", () => { act(); });
    this.panel.append(button);
    return button;
  }
}

/** A small link from a work panel to its section of the settings. */
export function settingsLink(doc: Document, section: string, text: string): HTMLButtonElement {
  const link = doc.createElement("button");
  link.type = "button";
  link.className = "settings-link";
  link.textContent = `⚙ ${text}`;
  link.title = `Открыть настройки: ${text}`;
  link.addEventListener("click", () => {
    link.dispatchEvent(new CustomEvent("aconsole:settings", { detail: section, bubbles: true }));
  });
  return link;
}
