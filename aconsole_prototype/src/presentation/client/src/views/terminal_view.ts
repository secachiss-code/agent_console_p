import { Terminal } from "@xterm/xterm";

export class TerminalView {
  private readonly terminal: Terminal;

  constructor(parent: HTMLElement) {
    this.terminal = new Terminal({
      cursorBlink: true,
      fontFamily: "IBM Plex Mono, monospace",
    });
    this.terminal.open(parent);
  }

  write(data: string): void {
    this.terminal.write(data);
  }
}
