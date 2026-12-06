import { describe, expect, it } from "vitest";

import {
  handleOutput,
  type TerminalSink,
} from "../../src/views/terminal_view";

const PTY_ID = "00112233-4455-6677-8899-aabbccddeeff";
const OTHER_PTY_ID = "00112233-4455-6677-8899-aabbccddeefe";
const OUTPUT_KIND = 0x01;
const INPUT_KIND = 0x02;
const HEADER_BYTES = 17;
const MAX_PAYLOAD_BYTES = 32 * 1024;

class TerminalSpy implements TerminalSink {
  readonly writes: Uint8Array[] = [];

  write(data: Uint8Array): void {
    this.writes.push(data.slice());
  }
}

function uuidBytes(value: string): Uint8Array {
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

function frame(
  kind: number,
  ptyId: string,
  payload: Uint8Array,
): ArrayBuffer {
  const wire = new Uint8Array(HEADER_BYTES + payload.byteLength);
  wire[0] = kind;
  wire.set(uuidBytes(ptyId), 1);
  wire.set(payload, HEADER_BYTES);
  return wire.buffer;
}

function bytes(values: Uint8Array): number[] {
  return Array.from(values);
}

describe("W06 binary PTY output", () => {
  it("writes ANSI and UTF-8 payload bytes to xterm unchanged", () => {
    const payload = new TextEncoder().encode(
      "\x1b[31mПривет\x1b[0m\r\n",
    );
    const terminal = new TerminalSpy();

    expect(handleOutput(frame(OUTPUT_KIND, PTY_ID, payload), PTY_ID, terminal)).toBe(
      true,
    );

    const received = terminal.writes[0];
    expect(terminal.writes).toHaveLength(1);
    expect(received).toBeDefined();
    expect(bytes(received!)).toEqual(bytes(payload));
    expect(bytes(received!)).toContain(0x1b);
    expect(new TextDecoder().decode(received)).toBe("\x1b[31mПривет\x1b[0m\r\n");
  });

  it("keeps a multibyte code point split across frames byte for byte", () => {
    const full = new TextEncoder().encode("Привет");
    const splitAt = 1;
    const terminal = new TerminalSpy();

    expect(
      handleOutput(
        frame(OUTPUT_KIND, PTY_ID, full.slice(0, splitAt)),
        PTY_ID,
        terminal,
      ),
    ).toBe(true);
    expect(
      handleOutput(
        frame(OUTPUT_KIND, PTY_ID, full.slice(splitAt)),
        PTY_ID,
        terminal,
      ),
    ).toBe(true);

    expect(terminal.writes).toHaveLength(2);
    const combined = new Uint8Array(full.byteLength);
    combined.set(terminal.writes[0]!, 0);
    combined.set(terminal.writes[1]!, splitAt);
    expect(bytes(combined)).toEqual(bytes(full));
    expect(new TextDecoder().decode(combined)).toBe("Привет");
  });

  it("rejects a foreign PTY, an INPUT frame, and a truncated header", () => {
    const payload = Uint8Array.of(0x61);
    const terminal = new TerminalSpy();

    expect(handleOutput(frame(OUTPUT_KIND, PTY_ID, payload), PTY_ID, terminal)).toBe(
      true,
    );
    expect(
      handleOutput(frame(OUTPUT_KIND, OTHER_PTY_ID, payload), PTY_ID, terminal),
    ).toBe(false);
    expect(handleOutput(frame(INPUT_KIND, PTY_ID, payload), PTY_ID, terminal)).toBe(
      false,
    );

    const truncated = new Uint8Array(HEADER_BYTES - 1);
    truncated[0] = OUTPUT_KIND;
    truncated.set(uuidBytes(PTY_ID).subarray(0, HEADER_BYTES - 2), 1);
    expect(handleOutput(truncated.buffer, PTY_ID, terminal)).toBe(false);
    expect(handleOutput(frame(OUTPUT_KIND, PTY_ID, payload), "not-a-uuid", terminal)).toBe(
      false,
    );

    expect(terminal.writes).toHaveLength(1);
    expect(bytes(terminal.writes[0]!)).toEqual(bytes(payload));
  });

  it("accepts the 17-byte header and 32 KiB payload bounds, and rejects more", () => {
    const terminal = new TerminalSpy();
    const empty = frame(OUTPUT_KIND, PTY_ID, new Uint8Array(0));
    const maximumPayload = new Uint8Array(MAX_PAYLOAD_BYTES).fill(0x7f);
    const maximum = frame(OUTPUT_KIND, PTY_ID, maximumPayload);
    const oversized = frame(
      OUTPUT_KIND,
      PTY_ID,
      new Uint8Array(MAX_PAYLOAD_BYTES + 1),
    );

    expect(empty.byteLength).toBe(HEADER_BYTES);
    expect(maximum.byteLength).toBe(HEADER_BYTES + MAX_PAYLOAD_BYTES);
    expect(oversized.byteLength).toBe(HEADER_BYTES + MAX_PAYLOAD_BYTES + 1);

    expect(handleOutput(empty, PTY_ID, terminal)).toBe(true);
    expect(handleOutput(maximum, PTY_ID, terminal)).toBe(true);
    expect(handleOutput(oversized, PTY_ID, terminal)).toBe(false);

    expect(terminal.writes).toHaveLength(2);
    expect(terminal.writes[0]?.byteLength).toBe(0);
    expect(bytes(terminal.writes[1]!)).toEqual(bytes(maximumPayload));
  });
});
