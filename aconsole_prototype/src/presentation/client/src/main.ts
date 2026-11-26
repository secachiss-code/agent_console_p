import { ShellView } from "./views/shell_view";

export function boot(root: HTMLElement): void {
  const shell = new ShellView(root);
  shell.mount("aconsole");
}

const app = document.querySelector("#app");
if (app instanceof HTMLElement) {
  boot(app);
}
