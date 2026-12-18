import { Terminal } from "@xterm/xterm";

const OUTPUT_FRAME_KIND = 0x01;
const HEADER_BYTES = 17;
const MAX_PAYLOAD_BYTES = 32 * 1024;
const MAX_FRAME_BYTES = HEADER_BYTES + MAX_PAYLOAD_BYTES;
const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface TerminalSink {
  write(data: Uint8Array): void;
}

/**
 * Deliver one binary PTY OUTPUT frame to the xterm sink.
 *
 * A frame is `type | UUID | payload`: one byte for the kind, 16 bytes for the
 * PTY id in network byte order, then at most 32 KiB of raw output. The payload
 * is passed through as bytes so ANSI escapes and partial UTF-8 sequences are
 * never decoded or otherwise rewritten.
 */
export function handleOutput(
  frame: ArrayBuffer,
  activePtyId: string,
  terminal: TerminalSink,
): boolean {
  if (!(frame instanceof ArrayBuffer)) {
    return false;
  }
  const length = frame.byteLength;
  if (length < HEADER_BYTES || length > MAX_FRAME_BYTES) {
    return false;
  }

  const bytes = new Uint8Array(frame);
  if (bytes[0] !== OUTPUT_FRAME_KIND) {
    return false;
  }

  const expectedId = parseUuid(activePtyId);
  if (expectedId === null) {
    return false;
  }
  for (let offset = 0; offset < expectedId.length; offset += 1) {
    if (bytes[offset + 1] !== expectedId[offset]) {
      return false;
    }
  }

  terminal.write(new Uint8Array(frame, HEADER_BYTES));
  return true;
}

export function parseUuid(value: string): Uint8Array | null {
  if (!UUID_PATTERN.test(value)) {
    return null;
  }
  const hex = value.replaceAll("-", "");
  const bytes = new Uint8Array(16);
  for (let offset = 0; offset < bytes.length; offset += 1) {
    bytes[offset] = Number.parseInt(
      hex.slice(offset * 2, offset * 2 + 2),
      16,
    );
  }
  return bytes;
}

export class TerminalView {
  private readonly terminal: Terminal;

  constructor(parent: HTMLElement) {
    this.terminal = new Terminal({
      cursorBlink: true,
      fontFamily: "IBM Plex Mono, ui-monospace, monospace",
      // The dense surface of the Liquid Glass theme (--solid) and its palette.
      theme: {
        background: "#0d131c", foreground: "#e6edf5", cursor: "#7cb9ff", cursorAccent: "#0d131c",
        selectionBackground: "rgba(124, 185, 255, 0.32)",
        black: "#1b2533", red: "#ff6b6b", green: "#4fce8f", yellow: "#f0b429",
        blue: "#7cb9ff", magenta: "#c49bff", cyan: "#5fd4e0", white: "#d5dee9",
        brightBlack: "#5b6b80", brightRed: "#ff8a8a", brightGreen: "#7fe0ad", brightYellow: "#ffd166",
        brightBlue: "#a8d1ff", brightMagenta: "#dbbfff", brightCyan: "#8fe6ef", brightWhite: "#f1f5f9",
      },
    });
    this.terminal.open(parent);
  }

  write(data: string | Uint8Array): void {
    this.terminal.write(data);
  }

  onData(listener: (data: string) => void): { dispose(): void } {
    return this.terminal.onData(listener);
  }

  focus(): void { this.terminal.focus(); }

  resize(cols: number, rows: number): void { this.terminal.resize(cols, rows); }

  reset(): void { this.terminal.reset(); }

  dispose(): void { this.terminal.dispose(); }

  handleOutput(frame: ArrayBuffer, activePtyId: string): boolean {
    return handleOutput(frame, activePtyId, this.terminal);
  }
}
