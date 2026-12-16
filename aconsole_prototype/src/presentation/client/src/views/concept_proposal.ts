/** How a proposal of a web model is shown to the person who decides on it. */

/** Lines removed and added, in order; a long text is compared by a plain cut-off. */
export function lineDiff(before: string, after: string): { readonly kind: "same" | "gone" | "new"; readonly text: string }[] {
  const a = before.split("\n").slice(0, 600);
  const b = after.split("\n").slice(0, 600);
  const table = Array.from({ length: a.length + 1 }, () => new Uint16Array(b.length + 1));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[i]![j] = a[i] === b[j] ? table[i + 1]![j + 1]! + 1 : Math.max(table[i + 1]![j]!, table[i]![j + 1]!);
    }
  }
  const out: { kind: "same" | "gone" | "new"; text: string }[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      out.push({ kind: "same", text: a[i]! });
      i += 1;
      j += 1;
    } else if (table[i + 1]![j]! >= table[i]![j + 1]!) {
      out.push({ kind: "gone", text: a[i]! });
      i += 1;
    } else {
      out.push({ kind: "new", text: b[j]! });
      j += 1;
    }
  }
  for (; i < a.length; i += 1) out.push({ kind: "gone", text: a[i]! });
  for (; j < b.length; j += 1) out.push({ kind: "new", text: b[j]! });
  return out;
}

/** The section of ``markdown`` under ``heading``, as the daemon replaces it. */
export function sectionOf(markdown: string, heading: string): string {
  const lines = markdown.split("\n");
  let fence = false;
  let start = -1;
  let level = 0;
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]!;
    if (/^\s*(```|~~~)/.test(line)) fence = !fence;
    const found = fence ? null : /^(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (found === null) continue;
    if (start >= 0 && found[1]!.length <= level) return lines.slice(start, index).join("\n").trim();
    if (start < 0 && found[2] === heading) {
      start = index + 1;
      level = found[1]!.length;
    }
  }
  return start < 0 ? "" : lines.slice(start).join("\n").trim();
}

/** Steps, files and links of a proposed plan, one line each. */
export function planLines(args: Record<string, unknown>): string[] {
  const nodes = Array.isArray(args["nodes"]) ? args["nodes"] as Record<string, unknown>[] : [];
  const lines = [`План: ${typeof args["title"] === "string" ? args["title"] : "без названия"}`];
  for (const node of nodes) {
    const title = typeof node["title"] === "string" ? node["title"] : String(node["key"] ?? "");
    const paths = Array.isArray(node["paths"]) ? (node["paths"] as unknown[]).map(String) : [];
    const after = Array.isArray(node["after"]) ? (node["after"] as unknown[]).map(String) : [];
    lines.push(`• ${String(node["key"] ?? "")}: ${title}` + (paths.length ? ` — файлы: ${paths.join(", ")}` : "")
      + (after.length ? ` — после: ${after.join(", ")}` : ""));
  }
  return lines;
}

export function parsed(args: string): Record<string, unknown> {
  try {
    const value = JSON.parse(args) as unknown;
    return typeof value === "object" && value !== null ? value as Record<string, unknown> : {};
  } catch {
    return {};
  }
}
