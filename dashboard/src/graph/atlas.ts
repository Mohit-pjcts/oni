// The map's geography, as pure functions: where every note sits, and the relief drawn from them.
//  - notes that belong together (a Space's folder) settle as one territory, and territories that link to each other are neighbours;
//  - the relief is a density field of the notes themselves, so high ground is where you know (and have linked) the most;
//  - tools are ports around the coast: they are how Oni reaches things that are not your notes.
import { forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";

export interface AtlasInput {
  n: number; links: [number, number][];
  /** Territory index of every note. */
  group: number[]; groups: number;
  /** Height / width of the free part of the window: the land grows along the long side. */
  aspect: number;
  /** Previous x,y pairs, so an edited Vault keeps its geography. NaN = a new note. */
  seed?: ArrayLike<number> | null;
}

interface N extends SimulationNodeDatum { i: number }

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const territory = (count: number) => 15 * Math.sqrt(count) + 16;

/** Positions (x,y pairs) for every note. Deterministic: the same Vault always gives the same map. */
export function layoutNotes({ n, links, group, groups, aspect, seed: kept }: AtlasInput): Float32Array {
  // Hills packed by forces stay about twice as tall as wide at most. A phone's screen is taller: there the rows of hills move apart.
  const apart = clamp(1 + (aspect - 2) * 0.3, 1, 1.4), seed = kept && apart > 1 ? Array.from(kept, (v, i) => (i % 2 ? v / apart : v)) : kept;
  const count = new Array<number>(groups).fill(0);
  for (const g of group) count[g]++;
  const known = (i: number) => !!seed && Number.isFinite(seed[2 * i]) && Number.isFinite(seed[2 * i + 1]);
  const a = Math.min(3.2, Math.max(0.45, aspect)), big = n > 600;

  // 1. the territories, as big circles; a kept map holds on to the centres it had
  const centres: N[] = Array.from({ length: groups }, (_, i) => {
    const r = 46 * Math.sqrt(i + 0.4), t = i * Math.PI * (3 - Math.sqrt(5));
    return { i, x: r * Math.cos(t) / Math.sqrt(a), y: r * Math.sin(t) * Math.sqrt(a) };
  });
  if (seed) for (let g = 0; g < groups; g++) {
    const mine = group.flatMap((x, i) => (x === g && known(i) ? [i] : []));
    if (!mine.length) continue;
    centres[g].fx = mine.reduce((s, i) => s + seed[2 * i], 0) / mine.length;
    centres[g].fy = mine.reduce((s, i) => s + seed[2 * i + 1], 0) / mine.length;
  }
  const between = new Map<string, { source: number; target: number; w: number }>();
  for (const [x, y] of links) {
    const [p, q] = [group[x], group[y]].sort((m, k) => m - k);
    if (p === q) continue;
    const key = `${p}:${q}`, old = between.get(key);
    if (old) old.w++; else between.set(key, { source: p, target: q, w: 1 });
  }
  const bridges = [...between.values()];
  forceSimulation<N>(centres).stop().alphaDecay(0.012)
    .force("link", forceLink<N, { source: number | N; target: number | N; w: number }>(bridges).distance((l) => 1.05 * (territory(count[(l.source as N).i]) + territory(count[(l.target as N).i]))).strength((l) => Math.min(0.25, 0.05 * l.w)))
    .force("x", forceX<N>(0).strength(0.045 * a)).force("y", forceY<N>(0).strength(0.045 / a))
    .force("collide", forceCollide<N>((d) => territory(count[d.i]) * (big ? 1.1 : 1.04)).iterations(3))
    .tick(360);

  // 2. the notes, each held loosely by its territory
  const nodes: N[] = Array.from({ length: n }, (_, i) => ({ i }));
  const placed = new Array<number>(groups).fill(0);
  for (const d of nodes) {
    const c = centres[group[d.i]], k = placed[group[d.i]]++, r = 9 * Math.sqrt(k + 0.4), t = k * Math.PI * (3 - Math.sqrt(5));
    d.x = known(d.i) ? seed![2 * d.i] : c.x! + r * Math.cos(t);
    d.y = known(d.i) ? seed![2 * d.i + 1] : c.y! + r * Math.sin(t);
  }
  // Each territory leans its own way, so they read as ridges and not as a tray of circles.
  const lean = Array.from({ length: groups }, (_, g) => { const t = (g * 2.399) % Math.PI; return [Math.cos(t), Math.sin(t)]; });
  const inner = links.filter(([x, y]) => group[x] === group[y]);
  // All together while that is quick. In a big Vault each territory settles by itself: a sum of small layouts takes a second where
  // one of thousands takes many, and the wider gaps between the territories do what the push between their notes did.
  const local = new Array<number>(n), sets = Array.from({ length: big ? groups : 1 }, () => ({ mine: [] as N[], ties: [] as { source: number; target: number }[] })), setOf = (i: number) => sets[big ? group[i] : 0];
  for (const d of nodes) local[d.i] = setOf(d.i).mine.push(d) - 1;
  for (const [x, y] of inner) setOf(x).ties.push({ source: local[x], target: local[y] });
  for (const { mine, ties } of sets) {
    const many = big && mine.length > 80;
    forceSimulation<N>(mine).stop().alpha(seed ? 0.2 : 1).alphaDecay(many && !seed ? 0.04 : 0.016)
      .force("link", forceLink<N, { source: number | N; target: number | N }>(ties).distance(27).strength(0.12))
      .force("charge", forceManyBody<N>().strength(-34).distanceMax(many ? 80 : 120).theta(many ? 1.2 : 0.9))
      .force("home", (alpha: number) => {
        for (const d of mine) {
          const c = centres[group[d.i]], [cos, sin] = lean[group[d.i]], dx = c.x! - d.x!, dy = c.y! - d.y!;
          const along = (dx * cos + dy * sin) * 0.055 * alpha, across = (dy * cos - dx * sin) * 0.2 * alpha;
          d.vx! += along * cos - across * sin; d.vy! += along * sin + across * cos;
        }
      })
      .force("collide", forceCollide<N>(8))
      .tick(seed ? 90 : many ? 110 : 300);
  }

  const out = new Float32Array(2 * n);
  for (const d of nodes) { out[2 * d.i] = d.x!; out[2 * d.i + 1] = d.y! * apart; }
  return out;
}

export interface Box { x0: number; y0: number; x1: number; y1: number }
export function boundsOf(xy: ArrayLike<number>, pad = 0): Box {
  const b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
  for (let i = 0; i < xy.length; i += 2) {
    b.x0 = Math.min(b.x0, xy[i]); b.x1 = Math.max(b.x1, xy[i]);
    b.y0 = Math.min(b.y0, xy[i + 1]); b.y1 = Math.max(b.y1, xy[i + 1]);
  }
  return xy.length ? { x0: b.x0 - pad, y0: b.y0 - pad, x1: b.x1 + pad, y1: b.y1 + pad } : { x0: -pad, y0: -pad, x1: pad, y1: pad };
}

/** `count` harbours evenly spaced (by distance, not angle) around `land`, on a rounded frame that makes use of the corners. */
export function harbours(land: Box, count: number, gap = 30): { x: number; y: number; angle: number }[] {
  const cx = (land.x0 + land.x1) / 2, cy = (land.y0 + land.y1) / 2;
  const rx = (land.x1 - land.x0) / 2 + gap * 1.4, ry = (land.y1 - land.y0) / 2 + gap;
  const steps = 720, pts = Array.from({ length: steps + 1 }, (_, k) => { const t = -Math.PI / 2 + (k / steps) * 2 * Math.PI; const round = (v: number) => Math.sign(v) * Math.abs(v) ** 0.62; return { x: cx + rx * round(Math.cos(t)), y: cy + ry * round(Math.sin(t)) }; });
  const along = [0];
  for (let k = 1; k <= steps; k++) along.push(along[k - 1] + Math.hypot(pts[k].x - pts[k - 1].x, pts[k].y - pts[k - 1].y));
  return Array.from({ length: count }, (_, i) => {
    const want = ((i + 0.5) / count) * along[steps];
    const p = pts[along.findIndex((d) => d >= want)];
    return { ...p, angle: Math.atan2((p.y - cy) / ry, (p.x - cx) / rx) };
  });
}

export interface Relief { levels: Float32Array[][]; box: Box }

/** Everything about the ground that takes time: positions (unless they are already known) and relief. */
export interface Survey { input: AtlasInput; known: Float32Array | null; weight: number[]; levels: number[] }
export function survey({ input, known, weight, levels }: Survey): { xy: Float32Array; relief: Relief } {
  const xy = known ?? layoutNotes(input);
  return { xy, relief: relief(xy, weight, levels) };
}

/** Contour lines of the notes' density: for each level, closed rings of x,y pairs. */
export function relief(xy: ArrayLike<number>, weight: ArrayLike<number>, levels: number[], sigma = 25, cell = 5): Relief {
  const box = boundsOf(xy, sigma * 3.6);
  const w = Math.max(3, Math.ceil((box.x1 - box.x0) / cell) + 1), h = Math.max(3, Math.ceil((box.y1 - box.y0) / cell) + 1);
  const f = new Float32Array(w * h), reach = Math.ceil((sigma * 3) / cell);
  for (let i = 0; i < weight.length; i++) {
    const gx = (xy[2 * i] - box.x0) / cell, gy = (xy[2 * i + 1] - box.y0) / cell;
    for (let y = Math.max(1, Math.floor(gy) - reach); y <= Math.min(h - 2, Math.ceil(gy) + reach); y++)
      for (let x = Math.max(1, Math.floor(gx) - reach); x <= Math.min(w - 2, Math.ceil(gx) + reach); x++)
        f[y * w + x] += weight[i] * Math.exp((-((x - gx) ** 2 + (y - gy) ** 2) * cell * cell) / (2 * sigma * sigma));
  }
  // A big Vault packs its territories evenly, which would be a tray of flat tables. Ground far inland rises instead, and the
  // heights stretch to the highest summit, so the largest territory still reads as a mountain and not as a stain.
  let peak = 0;
  for (const v of f) peak = Math.max(peak, v);
  const top = levels[levels.length - 1];
  if (peak > top * 1.5) {
    const broad = blur(f, w, h, Math.round((sigma * 1.5) / cell));
    let high = 0;
    for (let i = 0; i < f.length; i++) { f[i] = Math.min(f[i], top) * 0.35 + f[i] * (Math.max(0, broad[i]) / peak) ** 1.5; high = Math.max(high, f[i]); }
    const [low] = levels;
    levels = levels.map((l) => low / 2 + (high * 0.86 - low / 2) * ((l - low) / (top - low)) ** 1.2);  // closer together near the shore
  }
  // Weathering: contours wander a little (about half a note's spacing), the way ground does.
  const worn = new Float32Array(w * h);
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
    const X = x * cell, Y = y * cell;
    const sx = clamp(x + (9 * Math.sin(Y / 31 + 1.7) + 6 * Math.sin((X + Y) / 19)) / cell, 0, w - 1.001), sy = clamp(y + (9 * Math.sin(X / 27) + 6 * Math.sin((X - Y) / 17 + 0.6)) / cell, 0, h - 1.001);
    const ix = Math.floor(sx), iy = Math.floor(sy), u = sx - ix, v = sy - iy, k = iy * w + ix;
    worn[y * w + x] = (f[k] * (1 - u) + f[k + 1] * u) * (1 - v) + (f[k + w] * (1 - u) + f[k + w + 1] * u) * v;
  }
  return { box, levels: levels.map((l) => rings(worn, w, h, l).map((r) => r.map((v, k) => (k % 2 ? box.y0 : box.x0) + v * cell))) };
}

/** Three box blurs, which come close to a Gaussian and cost the same at any width. */
function blur(f: Float32Array, w: number, h: number, r: number): Float32Array {
  const a = f.slice(), b = new Float32Array(f.length);
  const run = (from: Float32Array, to: Float32Array, lines: number, length: number, step: number, stride: number) => {
    for (let l = 0; l < lines; l++) {
      let sum = 0;
      const at = (i: number) => (i < 0 || i >= length ? 0 : from[l * stride + i * step]);
      for (let i = -r; i <= r; i++) sum += at(i);
      for (let i = 0; i < length; i++) { to[l * stride + i * step] = sum / (2 * r + 1); sum += at(i + r + 1) - at(i - r); }
    }
  };
  for (let pass = 0; pass < 3; pass++) { run(a, b, h, w, 1, w); run(b, a, w, h, w, 1); }
  return a;
}

/** One pass of corner cutting: a line that stays smooth when the camera comes close. */
function soften(r: number[]): Float32Array {
  const out = new Float32Array(r.length * 2), n = r.length;
  for (let i = 0; i < n; i += 2) {
    const [x, y, u, v] = [r[i], r[i + 1], r[(i + 2) % n], r[(i + 3) % n]];
    out.set([x * 0.75 + u * 0.25, y * 0.75 + v * 0.25, x * 0.25 + u * 0.75, y * 0.25 + v * 0.75], i * 2);
  }
  return out;
}

/** Marching squares. The field's border is zero, so every contour closes on itself. */
function rings(f: Float32Array, w: number, h: number, level: number): Float32Array[] {
  const next = new Map<number, number[]>(), at = new Map<number, [number, number]>();
  const across = (x: number, y: number) => {  // the crossing on the edge going right from (x, y)
    const id = 2 * (y * w + x), a = f[y * w + x], b = f[y * w + x + 1];
    if (!at.has(id)) at.set(id, [x + (level - a) / (b - a), y]);
    return id;
  };
  const down = (x: number, y: number) => {
    const id = 2 * (y * w + x) + 1, a = f[y * w + x], b = f[(y + 1) * w + x];
    if (!at.has(id)) at.set(id, [x, y + (level - a) / (b - a)]);
    return id;
  };
  const join = (a: number, b: number) => { for (const [p, q] of [[a, b], [b, a]]) { const l = next.get(p); if (l) l.push(q); else next.set(p, [q]); } };
  for (let y = 0; y < h - 1; y++) for (let x = 0; x < w - 1; x++) {
    const k = y * w + x;
    const c = (f[k] > level ? 8 : 0) | (f[k + 1] > level ? 4 : 0) | (f[k + w + 1] > level ? 2 : 0) | (f[k + w] > level ? 1 : 0);
    if (c === 0 || c === 15) continue;
    const top = () => across(x, y), bottom = () => across(x, y + 1), left = () => down(x, y), right = () => down(x + 1, y);
    if (c === 5) { join(left(), top()); join(bottom(), right()); }
    else if (c === 10) { join(left(), bottom()); join(top(), right()); }
    else if (c === 1 || c === 14) join(left(), bottom());
    else if (c === 2 || c === 13) join(bottom(), right());
    else if (c === 3 || c === 12) join(left(), right());
    else if (c === 4 || c === 11) join(top(), right());
    else if (c === 6 || c === 9) join(top(), bottom());
    else join(left(), top());  // 7 and 8
  }
  const out: Float32Array[] = [], seen = new Set<number>();
  for (const start of next.keys()) {
    if (seen.has(start)) continue;
    const ring: number[] = [];
    for (let at_: number | undefined = start; at_ !== undefined; at_ = next.get(at_)!.find((q) => !seen.has(q))) { seen.add(at_); ring.push(...at.get(at_)!); }
    if (ring.length >= 8) out.push(soften(ring));
  }
  return out;
}
