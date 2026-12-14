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
    style(box, "width:280px;padding:12px;border:1px solid #2d3944;border-radius:10px;background:#171d23;" +
      "color:#e6edf3;font:13px/1.45 system-ui,sans-serif;box-shadow:0 6px 24px #0008");
    const head = document.createElement("strong");
    head.textContent = "AConsole";
    style(this.text, "margin:6px 0 10px;white-space:pre-wrap;overflow-wrap:anywhere");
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
      style(button, "padding:5px 10px;border-radius:6px;cursor:pointer;color:#e6edf3;font:inherit;" +
        `background:#1f272f;border:1px solid ${index === 0 ? "#4fb3ff" : "#2d3944"}`);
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
