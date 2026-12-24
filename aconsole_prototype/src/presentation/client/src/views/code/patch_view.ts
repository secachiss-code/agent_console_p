import { el } from "../diagnostics/dom";

/**
 * A unified diff of one file with old and new line numbers. Text goes in
 * through ``textContent``, so a patch that holds HTML stays text.
 */
export function renderPatch(doc: Document, diff: string): HTMLElement {
  const pre = el(doc, "pre", "code-patch");
  pre.tabIndex = 0;
  let old = 0;
  let now = 0;
  for (const line of diff.split("\n")) {
    if (/^(diff --git|index |--- |\+\+\+ |new file|deleted file|similarity|rename (from|to)|old mode|new mode)/.test(line)) {
      continue;
    }
    const hunk = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
    const row = el(doc, "span", "code-patch-line");
    let left = "";
    let right = "";
    if (hunk) {
      old = Number(hunk[1]);
      now = Number(hunk[2]);
      row.dataset.kind = "hunk";
    } else if (line.startsWith("+")) {
      right = String(now++);
      row.dataset.kind = "add";
    } else if (line.startsWith("-")) {
      left = String(old++);
      row.dataset.kind = "del";
    } else if (line.startsWith("\\")) {
      row.dataset.kind = "note";
    } else if (line !== "" || old || now) {
      left = String(old++);
      right = String(now++);
    }
    row.append(el(doc, "span", "code-line-no", left), el(doc, "span", "code-line-no", right),
      doc.createTextNode(`${line}\n`));
    pre.append(row);
  }
  return pre;
}

/** ``+12 −5`` of a diff, for headings. */
export function patchStats(diff: string): { readonly added: number; readonly removed: number } {
  let added = 0;
  let removed = 0;
  for (const line of diff.split("\n")) {
    if (line.startsWith("+") && !line.startsWith("+++")) added += 1;
    else if (line.startsWith("-") && !line.startsWith("---")) removed += 1;
  }
  return { added, removed };
}
