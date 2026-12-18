/** Squarified treemap: rectangles with areas of the values, in a fixed order. */

export interface Rect {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

/**
 * Lay ``values`` (already sorted, largest first) into ``box``. The same input
 * always gives the same rectangles, so a refresh does not move the map.
 */
export function squarify(values: readonly number[], box: Rect): Rect[] {
  const total = values.reduce((sum, value) => sum + Math.max(0, value), 0);
  if (total <= 0 || box.w <= 0 || box.h <= 0) return values.map(() => ({ x: box.x, y: box.y, w: 0, h: 0 }));
  const scale = (box.w * box.h) / total;
  const areas = values.map((value) => Math.max(0, value) * scale);
  const out: Rect[] = [];
  let rest = { ...box };
  let start = 0;
  while (start < areas.length) {
    const side = Math.min(rest.w, rest.h);
    let end = start + 1;
    let best = worstRatio(areas.slice(start, end), side);
    while (end < areas.length) {
      const next = worstRatio(areas.slice(start, end + 1), side);
      if (next > best) break;
      best = next;
      end += 1;
    }
    const row = areas.slice(start, end);
    const sum = row.reduce((a, b) => a + b, 0);
    if (rest.w >= rest.h) {
      const width = sum / rest.h;
      let y = rest.y;
      for (const area of row) {
        const height = width > 0 ? area / width : 0;
        out.push({ x: rest.x, y, w: width, h: height });
        y += height;
      }
      rest = { x: rest.x + width, y: rest.y, w: rest.w - width, h: rest.h };
    } else {
      const height = sum / rest.w;
      let x = rest.x;
      for (const area of row) {
        const width = height > 0 ? area / height : 0;
        out.push({ x, y: rest.y, w: width, h: height });
        x += width;
      }
      rest = { x: rest.x, y: rest.y + height, w: rest.w, h: rest.h - height };
    }
    start = end;
  }
  return out;
}

function worstRatio(row: readonly number[], side: number): number {
  const sum = row.reduce((a, b) => a + b, 0);
  if (sum <= 0 || side <= 0) return Number.POSITIVE_INFINITY;
  const high = Math.max(...row);
  const low = Math.min(...row);
  const square = side * side;
  return Math.max((square * high) / (sum * sum), (sum * sum) / (square * Math.max(low, 1e-9)));
}
