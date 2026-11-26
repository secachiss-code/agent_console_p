export class ShellView {
  constructor(private readonly root: HTMLElement) {}

  mount(text: string): void {
    this.root.replaceChildren();
    const block = document.createElement("pre");
    block.textContent = text;
    this.root.append(block);
  }
}
