// Where names go. Each name tries eight spots around its place; what matters most chooses first, nothing overlaps, and a name keeps
// its spot for as long as the spot is free. Pure, so it is tested without a screen.
export interface Box { x: number; y: number; w: number; h: number }
export interface Tag { key: string; x: number; y: number; w: number; h: number; /** in the middle of its place first (a district), not above it */ over: boolean; gap: number; /** from its roof down to its foot: a name below goes under that */ foot?: number; /** the spot to try first */ first?: number; /** what only this name keeps off */ avoid?: Box[] }
export interface Spot { slot: number; dx: number; dy: number }
export type Line = readonly [number, number, number, number];

const CLEAR = 8;
const around = (t: Tag): [number, number][] => {
  const { w, h, gap: g, foot = 0 } = t, under = foot + g, up = -h - g, side = g + 4;
  const ring: [number, number][] = [[-w / 2, up], [side * 0.6, up + g * 0.4], [-w - side * 0.6, up + g * 0.4], [side, -h / 2], [-w - side, -h / 2], [-w / 2, under], [side * 0.6, under], [-w - side * 0.6, under]];
  return t.over ? [[-w / 2, -h / 2], [-w / 2, -h * 1.7], [-w / 2, h * 0.7], [-w * 0.85, -h / 2], [-w * 0.15, -h / 2], [-w * 0.85, -h * 1.7], [-w * 0.15, -h * 1.7], [-w * 0.5, h * 1.6]] : ring;
};
const hit = (a: Box, b: Box, by: number) => a.x < b.x + b.w + by && a.x + a.w + by > b.x && a.y < b.y + b.h + by && a.y + a.h + by > b.y;
/** Whether a line runs through a box: cut the line to the box, side by side. */
export function through([x0, y0, x1, y1]: Line, b: Box, by = 4): boolean {
  let t0 = 0, t1 = 1; const dx = x1 - x0, dy = y1 - y0;
  for (const [p, q] of [[-dx, x0 - b.x + by], [dx, b.x + b.w + by - x0], [-dy, y0 - b.y + by], [dy, b.y + b.h + by - y0]]) {
    if (!p) { if (q < 0) return false; continue; }
    const r = q / p; if (p < 0) t0 = Math.max(t0, r); else t1 = Math.min(t1, r);
    if (t0 > t1) return false;
  }
  return true;
}

/** `tags` in order of what matters. A name without a free spot is left out. */
export function settle(tags: Tag[], taken: Box[], lines: Line[], room: Box, before: Map<string, Spot>): Map<string, Spot> {
  const out = new Map<string, Spot>(), used = [...taken];
  for (const t of tags) {
    const spots = around(t), was = before.get(t.key)?.slot ?? t.first, order = was === undefined ? spots.map((_, i) => i) : [was, ...spots.map((_, i) => i).filter((i) => i !== was)];
    for (const slot of order) {
      const [dx, dy] = spots[slot], b: Box = { x: t.x + dx, y: t.y + dy, w: t.w, h: t.h };
      if (b.x < room.x || b.y < room.y || b.x + b.w > room.x + room.w || b.y + b.h > room.y + room.h) continue;
      if (used.some((u) => hit(b, u, CLEAR)) || lines.some((l) => through(l, b)) || t.avoid?.some((u) => hit(b, u, 2))) continue;
      out.set(t.key, { slot, dx, dy }); used.push(b); break;
    }
  }
  return out;
}
