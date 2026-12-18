/** The card of the companion: at the top, because the sites keep the send button at the bottom. */
export class Card {
  private readonly host = document.createElement("div");
  private readonly text = document.createElement("p");
  private readonly buttons = document.createElement("div");

  constructor() {
    const root = this.host.attachShadow({ mode: "open" });
    style(this.host, "position:fixed;right:16px;top:72px;z-index:2147483647");
    const box = document.createElement("section");
    box.setAttribute("aria-label", "AConsole");
    // Liquid Glass of the console: glass level 3, the palette of .project/docs/18_LIQUID_GLASS_UI.md.
    style(box, "width:288px;padding:14px;border:1px solid rgb(255 255 255 / 12%);border-radius:16px;" +
      "background:rgb(21 29 41 / 82%);backdrop-filter:blur(24px) saturate(150%);" +
      "-webkit-backdrop-filter:blur(24px) saturate(150%);color:#f1f5f9;" +
      "font:13px/1.45 Inter,system-ui,sans-serif;" +
      "box-shadow:inset 0 1px 0 rgb(255 255 255 / 8%),0 16px 40px rgb(0 0 0 / 45%)");
    const head = document.createElement("strong");
    head.textContent = "AConsole";
    style(head, "display:flex;align-items:center;gap:8px;font-weight:700");
    const mark = document.createElement("span");
    style(mark, "width:14px;height:14px;border-radius:5px;" +
      "background:linear-gradient(135deg,#7cb9ff,#4b7fd1 60%,#2c4f8a);box-shadow:0 0 10px rgb(124 185 255 / 35%)");
    head.prepend(mark);
    style(this.text, "margin:8px 0 12px;color:#a5b4c7;white-space:pre-wrap;overflow-wrap:anywhere");
    this.text.setAttribute("role", "status");
    style(this.buttons, "display:flex;flex-wrap:wrap;gap:6px");
    box.append(head, this.text, this.buttons);
    root.append(box);
    document.documentElement.append(this.host);
  }

  say(text: string): void {
    if (this.text.textContent !== text) this.text.textContent = text;
  }

  actions(list: readonly (readonly [string, () => void])[]): void {
    this.buttons.replaceChildren(...list.map(([label, act], index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      style(button, "min-height:32px;padding:0 14px;border-radius:999px;cursor:pointer;font:inherit;" +
        (index === 0
          ? "border:0;background:linear-gradient(180deg,#8ec3ff,#5f9fe8);color:#08101c;font-weight:650"
          : "border:1px solid rgb(255 255 255 / 12%);background:rgb(255 255 255 / 4%);color:#f1f5f9"));
      // A click must not take the selection that a person has made in the answer.
      button.addEventListener("mousedown", (event) => { event.preventDefault(); });
      button.addEventListener("click", act);
      return button;
    }));
  }

  remove(): void {
    this.host.remove();
  }
}

function style(element: HTMLElement, css: string): void {
  element.style.cssText = css;
}
