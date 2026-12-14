/** Turn the part of a page that holds an answer into Markdown; links keep their addresses. */
export function markdownOf(root: Node): string {
  // Citations stand right after the full stop on the sites.
  return tidy(children(root)).replace(/([.!?…])(\[[^\]\n]+\]\(https?:)/g, "$1 $2");
}

const SKIPPED = new Set(["SCRIPT", "STYLE", "BUTTON", "SVG", "svg", "NOSCRIPT", "TEXTAREA", "INPUT", "SELECT", "TEMPLATE"]);
const BLOCKS = new Set(["P", "DIV", "SECTION", "ARTICLE", "HEADER", "FOOTER", "MAIN", "FIGURE", "DETAILS", "SUMMARY"]);

function tidy(text: string): string {
  return text.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
}

function children(node: Node): string {
  return Array.from(node.childNodes, render).join("");
}

function inline(node: Node): string {
  return children(node).replace(/\s+/g, " ").trim();
}

function render(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return (node.textContent ?? "").replace(/\s+/g, " ");
  if (!(node instanceof Element) || SKIPPED.has(node.tagName)) return "";
  if (node.getAttribute("aria-hidden") === "true" || node.hasAttribute("hidden")) return "";
  // A drawn formula keeps its source next to the glyphs.
  const formula = node.matches(".katex, mjx-container, math")
    ? node.querySelector("annotation[encoding='application/x-tex']")?.textContent : null;
  if (formula) return `$${formula.trim()}$`;
  // A group of citations is a label without a link: "site+1".
  if (node.matches("[class*='citation'], [data-pplx-citation]") && node.querySelector("a[href]") === null
    && node.closest("a[href]") === null) {
    const [text, url] = [inline(node), node.getAttribute("data-pplx-citation-url") ?? ""];
    if (/^https?:/.test(url)) return ` [${text}](${safeUrl(url)})`;
    return text === "" ? "" : ` (${text})`;
  }
  const heading = /^H([1-6])$/.exec(node.tagName);
  if (heading) return `\n\n${"#".repeat(Number(heading[1]))} ${inline(node)}\n\n`;
  switch (node.tagName) {
    case "BR": return "\n";
    case "HR": return "\n\n---\n\n";
    case "STRONG": case "B": return wrapped(node, "**");
    case "EM": case "I": return wrapped(node, "*");
    case "CODE": return `\`${node.textContent ?? ""}\``;
    case "PRE": return code(node);
    case "A": return link(node);
    case "IMG": return "";
    case "BLOCKQUOTE": return `\n\n${quoted(tidy(children(node)))}\n\n`;
    case "UL": case "OL": return list(node);
    case "TABLE": return table(node);
    default: return BLOCKS.has(node.tagName) ? `\n\n${children(node)}\n\n` : children(node);
  }
}

function wrapped(node: Element, mark: string): string {
  const text = inline(node);
  return text === "" ? "" : `${mark}${text}${mark}`;
}

function quoted(text: string): string {
  return text.split("\n").map((line) => `> ${line}`.trimEnd()).join("\n");
}

function code(node: Element): string {
  const inner = node.querySelector("code") ?? node;
  const language = /language-([\w+#-]+)/.exec(inner.className)?.[1] ?? "";
  const text = (inner.textContent ?? "").replace(/\n+$/, "");
  const fence = text.includes("```") ? "````" : "```";
  return `\n\n${fence}${language}\n${text}\n${fence}\n\n`;
}

function link(node: Element): string {
  const address = node instanceof HTMLAnchorElement ? node.href : "";
  const text = inline(node).replace(/[[\]]/g, "");
  if (!/^https?:/.test(address)) return text;
  return `[${text || new URL(address).hostname}](${safeUrl(address)})`;
}

function safeUrl(address: string): string {
  return address.replace(/[()\s<>]/g, (char) => `%${char.charCodeAt(0).toString(16).padStart(2, "0")}`);
}

function list(node: Element): string {
  const ordered = node.tagName === "OL";
  const first = Number(node.getAttribute("start") ?? 1) || 1;
  const items = Array.from(node.children).filter((item) => item.tagName === "LI").map((item, index) => {
    const mark = ordered ? `${first + index}. ` : "- ";
    return mark + tidy(children(item)).replace(/\n{2,}(?=\s*(?:[-`]|\d+\.))/g, "\n")
      .split("\n").join(`\n${" ".repeat(mark.length)}`);
  });
  return `\n\n${items.join("\n")}\n\n`;
}

function table(node: Element): string {
  const rows = Array.from(node.querySelectorAll("tr"), (row) =>
    Array.from(row.children, (cell) => inline(cell).replace(/\|/g, "\\|")));
  const [head, ...body] = rows;
  if (head === undefined) return "";
  const line = (cells: readonly string[]): string => `| ${cells.join(" | ")} |`;
  return `\n\n${[line(head), line(head.map(() => "---")), ...body.map(line)].join("\n")}\n\n`;
}
