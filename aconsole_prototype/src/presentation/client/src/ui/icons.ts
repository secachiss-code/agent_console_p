/** Line pictograms of one weight: 16 px, 1.75 px stroke, drawn in currentColor. */
const PATHS = {
  prompt: "M3 4l4 4-4 4M9 12h4",
  document: "M3 1.5h6l4 4v9H3zM9 2v4h4M5.5 9h5M5.5 11.5H9",
  terminal: "M2 3h12v10H2zM4.5 6l2 2-2 2M8.5 10h3",
  web: "M14 8a6 6 0 1 1-12 0 6 6 0 1 1 12 0ZM2 8h12M8 2c-3.5 3-3.5 9 0 12 3.5-3 3.5-9 0-12",
  plan: "M2 4l1.2 1.2L5.7 2.7M8 4h6M2 9l1.2 1.2L5.7 7.7M8 9h6M8 13h4",
  diff: "M2 5h11l-3-3M14 11H3l3 3",
  concepts: "M6 11c0-2-2.5-2-2.5-5a4.5 4.5 0 1 1 9 0c0 3-2.5 3-2.5 5zM6.5 14h3",
  tokens: "M3 13V9M8 13V3M13 13V6",
  index: "M8 4C6 2.5 4 2.5 1.5 3v9c2.5-.5 4.5-.5 6.5 1 2-1.5 4-1.5 6.5-1V3C12 2.5 10 2.5 8 4v9",
  shield: "M8 1.5l5.5 2v4c0 3-2.7 5.3-5.5 7-2.8-1.7-5.5-4-5.5-7v-4zM5.5 7.7l1.7 1.7 3.4-3.6",
  plus: "M8 3.5v9M3.5 8h9",
  close: "M4.5 4.5l7 7M11.5 4.5l-7 7",
  folder: "M2.5 4.5h4l1.5 1.5h5.5v6.5h-11zM8 8v3M6.5 9.5h3",
  side: "M2.5 3.5h11v9h-11zM8 3.5v9",
  gear: "M7 1h2l.4 1.7 1.35.56 1.5-.9 1.4 1.4-.9 1.5.55 1.34L15 7v2l-1.7.4-.55 1.35.9 1.5-1.4 1.4-1.5-.9-1.35.55L9 15H7" +
    "l-.4-1.7-1.35-.55-1.5.9-1.4-1.4.9-1.5L2.7 9.4 1 9V7l1.7-.4.55-1.35-.9-1.5 1.4-1.4 1.5.9L6.6 2.7Z" +
    "M8 5.25a2.75 2.75 0 1 0 0 5.5 2.75 2.75 0 1 0 0-5.5Z",
} as const;

export type IconName = keyof typeof PATHS;

const SVG = "http://www.w3.org/2000/svg";

export function icon(doc: Document, name: IconName): SVGSVGElement {
  const svg = doc.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", "16");
  svg.setAttribute("height", "16");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", "icon");
  const path = doc.createElementNS(SVG, "path");
  path.setAttribute("d", PATHS[name]);
  svg.append(path);
  return svg;
}

/** A button that shows only a pictogram; its name is in aria-label and the tooltip. */
export function iconButton(doc: Document, name: IconName, label: string, className = ""): HTMLButtonElement {
  const button = doc.createElement("button");
  button.type = "button";
  button.className = `icon-button ${className}`.trim();
  button.title = label;
  button.setAttribute("aria-label", label);
  if (typeof doc.createElementNS === "function") button.append(icon(doc, name));
  return button;
}
