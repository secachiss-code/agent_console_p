/** Small builders of plain DOM for the Diagnostics views. */

export function el<K extends keyof HTMLElementTagNameMap>(
  doc: Document, tag: K, className?: string, text?: string,
): HTMLElementTagNameMap[K] {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

export function button(doc: Document, label: string, act: () => void, className?: string): HTMLButtonElement {
  const node = el(doc, "button", className, label);
  node.type = "button";
  node.addEventListener("click", act);
  return node;
}

/** A bar whose length is ``value`` of ``max``; the number is always written next to it. */
export function meter(doc: Document, value: number, max: number, severity = ""): HTMLElement {
  const track = el(doc, "span", "diag-meter");
  track.setAttribute("aria-hidden", "true");
  const fill = el(doc, "span", "diag-meter-fill");
  if (severity) fill.dataset.severity = severity;
  fill.style.width = `${max > 0 ? Math.max(2, Math.round((value / max) * 100)) : 0}%`;
  track.append(fill);
  return track;
}

/** The most severe level present, for colour and wording. */
export function worst(errors: number, warnings: number): string {
  return errors > 0 ? "error" : warnings > 0 ? "warning" : "info";
}
