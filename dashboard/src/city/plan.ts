// Lays the city out: which ground each district gets, its streets, and the plot of every note. Pure and repeatable: the same notes
// give the same city, whatever the window's shape. Units are metres of a model, x to the right and z towards the viewer.

export type Pt = readonly [number, number];
export type Family = "slim" | "stepped" | "court" | "terrace" | "low";

export interface NoteIn { id: string; degree: number; size: number; home: boolean }
export interface DistrictIn { id: string; label: string; space: string | null; notes: number[] }
export interface Building { note: number; x: number; z: number; w: number; d: number; h: number; turn: number; family: Family; fill: number; seed: number }
export interface District { id: string; label: string; space: string | null; ground: Pt[]; blocks: Pt[][]; x: number; z: number; top: number; notes: number[] }
export interface CityPlan { buildings: Building[]; districts: District[]; downtown: Pt[]; outline: Pt[]; trees: { x: number; z: number; r: number }[]; half: Pt }

const AVENUE = 5.5, PLOT = 9.2, STREET = 3.4, DOWNTOWN = 18_600, DEEP = 1.42;

/** The same number for the same words, between 0 and 1. */
export function chance(text: string, salt = 0): number {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  h = Math.imul(h ^ (h >>> 15), 2246822507); h = Math.imul(h ^ (h >>> 13), 3266489909);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

export const area = (p: Pt[]) => { let s = 0; for (let i = 0; i < p.length; i++) { const a = p[i], b = p[(i + 1) % p.length]; s += a[0] * b[1] - b[0] * a[1]; } return s / 2; };
export function middle(p: Pt[]): Pt {
  let x = 0, z = 0, s = 0;
  for (let i = 0; i < p.length; i++) { const a = p[i], b = p[(i + 1) % p.length], c = a[0] * b[1] - b[0] * a[1]; s += c; x += (a[0] + b[0]) * c; z += (a[1] + b[1]) * c; }
  return s ? [x / (3 * s), z / (3 * s)] : p[0] ?? [0, 0];
}
/** What is left of a convex shape where nx·x + nz·z <= c. */
function cut(p: Pt[], nx: number, nz: number, c: number): Pt[] {
  const out: Pt[] = [];
  for (let i = 0; i < p.length; i++) {
    const a = p[i], b = p[(i + 1) % p.length], da = nx * a[0] + nz * a[1] - c, db = nx * b[0] + nz * b[1] - c;
    if (da <= 0) out.push(a);
    if ((da < 0 && db > 0) || (da > 0 && db < 0)) { const t = da / (da - db); out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
  }
  return out;
}
/** A convex shape made smaller by `by` on every side. Shapes run so that area() is positive. */
export function shrink(p: Pt[], by: number): Pt[] {
  let out = p;
  for (let i = 0; i < p.length; i++) {
    const a = p[i], b = p[(i + 1) % p.length], l = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (l < 1e-6) continue;
    const nx = (b[1] - a[1]) / l, nz = -(b[0] - a[0]) / l;
    out = cut(out, nx, nz, nx * a[0] + nz * a[1] - by);
  }
  return out;
}
export const inside = (p: Pt[], x: number, z: number) => p.every((a, i) => { const b = p[(i + 1) % p.length]; return (b[0] - a[0]) * (z - a[1]) - (b[1] - a[1]) * (x - a[0]) >= -1e-6; });

/** A rounded rectangle with the given area. */
function outlineOf(size: number): { outline: Pt[]; half: Pt } {
  const n = 2.7, fill = 3.5, a = Math.sqrt(size / (fill * DEEP)), b = a * DEEP;
  const outline = Array.from({ length: 72 }, (_, i): Pt => { const t = (i / 72) * 2 * Math.PI, c = Math.cos(t), s = Math.sin(t); return [Math.sign(c) * a * Math.abs(c) ** (2 / n), Math.sign(s) * b * Math.abs(s) ** (2 / n)]; });
  const k = Math.sqrt(size / area(outline));
  return { outline: outline.map(([x, z]): Pt => [x * k, z * k]), half: [a * k, b * k] };
}

/** Shares the ground out: every district gets a convex piece of about the size it needs. Number 0 is downtown and stays in the middle. */
function share(outline: Pt[], half: Pt, need: number[]): Pt[][] {
  const n = need.length, at = need.map((_, i): [number, number] => {
    if (!i) return [0, 0];
    const t = i * 2.39996 - 0.9, r = 0.62 + 0.2 * Math.sqrt(i / n);
    return [Math.cos(t) * half[0] * r, Math.sin(t) * half[1] * r];
  });
  const w = need.map((a) => a / Math.PI);
  let cells: Pt[][] = [];
  for (let round = 0; round < 160; round++) {
    cells = at.map((p, i) => {
      let c = outline;
      for (let j = 0; j < n && c.length; j++) if (j !== i) {
        const q = at[j], nx = 2 * (q[0] - p[0]), nz = 2 * (q[1] - p[1]);
        c = cut(c, nx, nz, q[0] ** 2 + q[1] ** 2 - p[0] ** 2 - p[1] ** 2 + w[i] - w[j]);
      }
      return c;
    });
    if (round === 159) break;
    for (let i = 0; i < n; i++) {
      const has = cells[i].length > 2 ? area(cells[i]) : 0;
      w[i] += ((need[i] - has) / Math.PI) * (round < 110 ? 0.45 : 0.25);
      if (i && has > 1) { const m = middle(cells[i]); at[i][0] += (m[0] - at[i][0]) * 0.7; at[i][1] += (m[1] - at[i][1]) * 0.7; }
    }
    // No district may swallow another one's middle.
    for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) if (i !== j) w[i] = Math.min(w[i], w[j] + ((at[i][0] - at[j][0]) ** 2 + (at[i][1] - at[j][1]) ** 2) * 0.92);
  }
  return cells;
}

interface Plot { x: number; z: number; from: number }

/** The street grid of one district: blocks of 2 by 3 plots, turned its own way, as far as they fit on its ground. */
function streets(ground: Pt[], turn: number, long: number, plot: number): { plots: Plot[]; blocks: Pt[][] } {
  const [cx, cz] = middle(ground), c = Math.cos(turn), s = Math.sin(turn), at = (u: number, v: number): Pt => [cx + u * c - v * s, cz + u * s + v * c];
  const reach = Math.max(...ground.map(([x, z]) => Math.hypot(x - cx, z - cz))), bu = long * plot + STREET, bv = 2 * plot + STREET;
  const plots: Plot[] = [], blocks: Pt[][] = [];
  for (let i = -Math.ceil(reach / bu) - 1; i <= Math.ceil(reach / bu) + 1; i++) for (let j = -Math.ceil(reach / bv) - 1; j <= Math.ceil(reach / bv) + 1; j++) {
    const u0 = i * bu - (long * plot) / 2, v0 = j * bv - plot;
    let block: Pt[] = ground;
    // The pavement: the block's rectangle, cut off where the district ends.
    for (const [nx, nz, d] of [[c, s, u0 + long * plot], [-c, -s, -u0], [-s, c, v0 + 2 * plot], [s, -c, -v0]]) block = cut(block, nx, nz, d + nx * cx + nz * cz);
    if (block.length < 3 || area(block) < plot * plot * 0.8) continue;
    blocks.push(block);
    for (let a = 0; a < long; a++) for (let b = 0; b < 2; b++) {
      const u = u0 + (a + 0.5) * plot, v = v0 + (b + 0.5) * plot, k = plot * 0.4;
      if ([[-k, -k], [k, -k], [k, k], [-k, k]].every(([du, dv]) => inside(ground, ...at(u + du, v + dv)))) { const [x, z] = at(u, v); plots.push({ x, z, from: Math.hypot(u, v) }); }
    }
  }
  return { plots, blocks };
}

/** Links run from 0 to 185 with a middle of 6: a straight scale would show a few towers and a flat field. */
export const heightOf = (degree: number) => 3.4 + 25 * Math.pow(Math.min(1, Math.log1p(degree) / Math.log1p(190)), 1.75);
/** How much of the front has windows: a short note has a few, a long one is full of them. */
export const fillOf = (size: number) => Math.max(0.1, Math.min(1, (Math.log2(Math.max(size, 256)) - 8.5) / 6.6));

function familyOf(h: number, pick: number, taste: number): Family {
  if (h > 15) return pick < 0.5 ? "slim" : "stepped";
  if (h > 8.5) return pick < 0.22 + 0.3 * taste ? "stepped" : pick < 0.55 ? "terrace" : pick < 0.8 - 0.15 * taste ? "court" : "slim";
  return pick < 0.42 ? "low" : pick < 0.72 ? "court" : "terrace";
}

export function planCity(notes: NoteIn[], districts: DistrictIn[]): CityPlan {
  const names = districts.map((d) => d.id), room = districts.map((d) => Math.ceil(d.notes.length * 1.12) + 3);
  const turns = names.map((n) => (0.24 + 0.5 * chance(n, 3)) * (chance(n, 4) < 0.5 ? -1 : 1)), longs = names.map((n) => (chance(n, 5) < 0.5 ? 3 : 4));
  const each = PLOT * PLOT * 1.5;
  let need = room.map((r) => r * each + 260), shape = outlineOf(1), cells: Pt[][] = [], grids: ReturnType<typeof streets>[] = [];
  // A grid never fills its ground exactly, so the ground is shared out a few times, each time by what the last one was short of.
  for (let round = 0; round < 5; round++) {
    shape = outlineOf(DOWNTOWN + need.reduce((a, b) => a + b, 0));
    cells = share(shape.outline, shape.half, [DOWNTOWN, ...need]);
    grids = districts.map((_, i) => { const g = shrink(cells[i + 1], AVENUE / 2); return g.length > 2 ? streets(g, turns[i], longs[i], PLOT) : { plots: [], blocks: [] }; });
    need = need.map((a, i) => a * Math.max(0.82, Math.min(1.3, room[i] / Math.max(1, grids[i].plots.length))));
  }
  const buildings: Building[] = [], trees: CityPlan["trees"] = [];
  const done = districts.map((d, i): District => {
    let g = grids[i], plot = PLOT;
    // Ground that stayed too tight gets smaller plots rather than a note without a place.
    while (g.plots.length < d.notes.length && plot > 1.5) { plot *= 0.95; g = streets(shrink(cells[i + 1], AVENUE / 2), turns[i], longs[i], plot); }
    const plots = [...g.plots].sort((a, b) => a.from - b.from), taste = chance(d.id, 9);
    // The tall ones stand near the middle, but not in a perfect cone.
    const order = [...d.notes].sort((a, b) => Number(notes[b].home) - Number(notes[a].home) || rank(notes[b]) - rank(notes[a]) || notes[a].id.localeCompare(notes[b].id));
    const home = notes[order[0]]?.home && d.notes.length > 11 && plots.length >= d.notes.length + 3;
    if (home) { const [sq] = plots; plots.splice(1, 3).forEach((p) => trees.push({ x: p.x, z: p.z, r: 1.7 }, { x: (p.x + sq.x) / 2, z: (p.z + sq.z) / 2, r: 1.3 })); }
    let top = 0;
    order.forEach((n, k) => {
      const p = plots[k], note = notes[n], pick = chance(note.id, 1), h = heightOf(note.degree), family = familyOf(h, pick, taste);
      const wide = family === "slim" ? 0.62 : family === "court" ? 0.88 : 0.8, vary = 0.92 + 0.14 * chance(note.id, 2);
      buildings.push({ note: n, x: p.x, z: p.z, w: plot * wide * vary, d: plot * wide * (1.96 - vary), h, turn: -turns[i] + (chance(note.id, 6) < 0.5 ? 0 : Math.PI / 2), family, fill: fillOf(note.size), seed: chance(note.id, 7) });
      top = Math.max(top, h);
    });
    // Plots nobody has built on yet are small greens.
    plots.slice(order.length).forEach((p, k) => { for (let t = 0; t < 3; t++) { const a = chance(`${d.id}${k}`, t) * 6.283, r = plot * 0.28; trees.push({ x: p.x + Math.cos(a) * r, z: p.z + Math.sin(a) * r, r: 1.1 + 0.9 * chance(`${d.id}${k}`, t + 20) }); } });
    const [x, z] = middle(cells[i + 1]);
    return { id: d.id, label: d.label, space: d.space, ground: shrink(cells[i + 1], AVENUE / 2 - 0.8), blocks: g.blocks, x, z, top, notes: d.notes };
  });
  return { buildings, districts: done, downtown: shrink(cells[0], AVENUE / 2), outline: shape.outline, trees, half: shape.half };
}
const rank = (n: NoteIn) => Math.log1p(n.degree) + 1.1 * chance(n.id, 8);
