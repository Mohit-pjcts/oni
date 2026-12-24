// Where the city's traffic runs, and when: cars around the districts, a train over the bridge and around downtown, two ferries in the
// harbour. Pure, so it can be tested without a screen. Everything is a closed way with a point every metre.
import { within, type CityPlan, type Pt } from "./plan";

export type P3 = [x: number, y: number, z: number];

/** A closed way, asked for by how far along it something is. */
export class Way {
  readonly long: number;
  constructor(readonly at: P3[]) { this.long = at.length; }
  /** The same way with a point every metre, or as near to that as it closes. */
  static of(p: P3[]): Way {
    const far = [0]; p.forEach((a, i) => { const b = p[(i + 1) % p.length]; far.push(far[i] + Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2])); });
    const n = Math.max(4, Math.round(far[p.length])), out: P3[] = []; let i = 0;
    for (let k = 0; k < n; k++) { const s = (k / n) * far[p.length]; while (far[i + 1] < s) i++; const a = p[i], b = p[(i + 1) % p.length], t = (s - far[i]) / (far[i + 1] - far[i] || 1); out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]); }
    return new Way(out);
  }
  /** Corners become curves: every point moves to the middle of its neighbours up to `by` metres away, `times` over. */
  round(by: number, times = 2): Way {
    let p = this.at; const n = p.length;
    for (let r = 0; r < times; r++) p = p.map((_, i) => { const m: P3 = [0, 0, 0]; for (let k = -by; k <= by; k++) { const q = p[(i + k + n) % n]; for (let c = 0; c < 3; c++) m[c] += q[c] / (2 * by + 1); } return m; });
    return new Way(p);
  }
  point(s: number): P3 { const n = this.long, u = ((s % n) + n) % n, i = Math.floor(u), t = u - i, a = this.at[i], b = this.at[(i + 1) % n]; return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t]; }
  /** Something `size` long with its middle at `s`: where it is and which way it points. */
  pose(s: number, size: number): { at: P3; heading: number } { const a = this.point(s - size / 2), b = this.point(s + size / 2); return { at: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2], heading: Math.atan2(b[2] - a[2], b[0] - a[0]) }; }
  /** The place on the way nearest to a point. */
  near(x: number, z: number): number { let best = 0, d = Infinity; this.at.forEach((p, i) => { const q = Math.hypot(p[0] - x, p[2] - z); if (q < d) { d = q; best = i; } }); return best; }
}

/** The line that runs `by` outside a shape. */
export function outside(p: readonly Pt[], by: number): Pt[] {
  const normal = (a: Pt, b: Pt): Pt => { const l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1; return [(b[1] - a[1]) / l, -(b[0] - a[0]) / l]; };
  return p.map((q, i) => { const m = normal(p[(i + p.length - 1) % p.length], q), n = normal(q, p[(i + 1) % p.length]), x = m[0] + n[0], z = m[1] + n[1], l = Math.hypot(x, z) || 1, k = Math.min(1.5, 2 / l); return [q[0] + (x / l) * by * k, q[1] + (z / l) * by * k]; });
}

/** The bridge: from the city's shore to the one across the water. */
export function bridgeOf({ outline, half: [a, b] }: CityPlan): { from: Pt; to: Pt } {
  let k = 0.7; while (within(outline, -a * k, b * 0.72 * k)) k += 0.01;
  return { from: [-a * (k - 0.03), b * 0.72 * (k - 0.03)], to: [-a * 1.72, b * 1.24] };
}

// ---- cars --------------------------------------------------------------------------------------------------------------------
export interface Street { way: Way; cars: number; speed: number }
/** Cars go around a district with it on their left, so that on every avenue the two directions keep to their own side, as in Hong Kong. */
export function streets(plan: CityPlan): Street[] {
  const ring = (p: readonly Pt[], by = 1) => Way.of(outside(p, by).reverse().map(([x, z]): P3 => [x, 0.1, z])).round(2, 1);
  const out: Street[] = [{ way: ring(plan.downtown), cars: 0, speed: 7 }];
  // The two boulevards: down one side, around the garden, and back on the other.
  for (const side of [1, -1]) {
    const l = Math.hypot(42, 28), u: Pt = [(42 * side) / l, 28 / l]; let end = 20; while (within(plan.downtown, u[0] * end, u[1] * end) && within(plan.downtown, -u[0] * end, -u[1] * end)) end++;
    end -= 4; const lane = 1.7, at = (d: number, off: number): P3 => [u[0] * d - u[1] * off, 0.25, u[1] * d + u[0] * off], half: P3[] = [], start = Math.asin(lane / 13.8);
    half.push(at(end, -lane), at(16, -lane)); for (let k = 0; k <= 12; k++) { const t = -start - ((Math.PI - 2 * start) * k) / 12; half.push(at(Math.cos(t) * 13.8, Math.sin(t) * 13.8)); } half.push(at(-16, -lane), at(-end, -lane));
    out.push({ way: Way.of([...half, ...half.map(([x, y, z]): P3 => [-x, y, -z])]).round(1, 1), cars: 0, speed: 6 });
  }
  for (const d of [...plan.districts].sort((p, q) => q.notes.length - p.notes.length).slice(0, 12)) out.push({ way: ring(d.ground), cars: 0, speed: 5.5 + (d.notes.length % 4) * 0.8 });
  // Downtown is the busiest: a car every 18 metres there, every 26 elsewhere, and never more than 130 together.
  out.forEach((s, i) => { s.cars = Math.max(2, Math.floor(s.way.long / (i < 3 ? 18 : 26))); });
  const sum = (l: Street[]) => l.reduce((n, s) => n + s.cars, 0), rest = out.slice(3), room = 130 - sum(out.slice(0, 3)), have = sum(rest); if (have > room) rest.forEach((s) => { s.cars = Math.max(2, Math.floor((s.cars * room) / have)); });
  return out;
}
/** How far along its street a car is. They slow down, stop and go on in waves, and a wave is as long as the street, so none runs into the next. */
export function carAt({ way, cars, speed }: Street, car: number, t: number): number {
  const own = (car / cars) * way.long, swing = Math.min(1.5, (0.8 * way.long) / (2 * Math.PI * speed)); return own + speed * (t + swing * Math.sin(t / swing + (2 * Math.PI * own) / way.long));
}

// ---- a timetable ---------------------------------------------------------------------------------------------------------------
/** Along a closed way with stops: speeds up over `ramp` seconds, slows down as gently, and waits. */
export class Timetable {
  readonly period: number; private legs: { from: number; long: number; time: number }[];
  constructor(way: Way, private stops: number[], speed: number, private wait: number, private ramp = 3) {
    this.legs = stops.map((from, i) => { const long = (((stops[(i + 1) % stops.length] - from) % way.long) + way.long) % way.long || way.long; return { from, long, time: Math.max(long / speed + ramp, 2 * ramp) }; });
    this.period = this.legs.reduce((s, l) => s + l.time + wait, 0);
  }
  at(t: number): { s: number; speed: number } {
    let u = ((t % this.period) + this.period) % this.period;
    for (const { from, long, time } of this.legs) {
      if (u < this.wait) return { s: from, speed: 0 };
      u -= this.wait;
      if (u < time) { const v = long / (time - this.ramp), r = this.ramp, back = time - u; if (u < r) return { s: from + (v * u * u) / (2 * r), speed: (v * u) / r }; if (back < r) return { s: from + long - (v * back * back) / (2 * r), speed: (v * back) / r }; return { s: from + v * (u - r / 2), speed: v }; }
      u -= time;
    }
    return { s: this.stops[0], speed: 0 };
  }
  /** The first moment at which it is at `s`. */
  when(s: number, way: Way): number { let best = 0, d = Infinity; for (let t = 0; t < this.period; t += 0.1) { const off = Math.abs(((((this.at(t).s - s) % way.long) + way.long * 1.5) % way.long) - way.long / 2); if (off < d) { d = off; best = t; } } return best; }
}

// ---- the train -----------------------------------------------------------------------------------------------------------------
export interface Rails { way: Way; /** the part that stands on a viaduct in the city, once for both directions */ deck: [from: number, to: number]; stations: number[]; table: Timetable; /** when the timetable has it at the city's end of the bridge, coming in */ start: number }
const OVER = 5.4, BRIDGE = 3.7;
/** Over the bridge, above the avenues to downtown, twice around it and back. Beyond the bridge it turns on a loop, mostly out of sight. */
export function rails(plan: CityPlan): Rails | null {
  const { from, to } = bridgeOf(plan), rings = [plan.downtown, ...plan.districts.map((d) => d.ground)].map((p) => outside(p, 2.1)), node: { p: Pt; ring: number }[] = rings.flatMap((r, ring) => r.map((p) => ({ p, ring })));
  const first: number[] = []; rings.reduce((s, r, i) => { first[i] = s; return s + r.length; }, 0);
  const gap = (i: number, j: number) => Math.hypot(node[i].p[0] - node[j].p[0], node[i].p[1] - node[j].p[1]);
  // The shortest way along the avenues, from where the bridge lands to the ring around downtown.
  let start = 0; node.forEach(({ p }, i) => { if (Math.hypot(p[0] - from[0], p[1] - from[1]) < Math.hypot(node[start].p[0] - from[0], node[start].p[1] - from[1])) start = i; });
  const cost = new Float64Array(node.length).fill(Infinity), before = new Int32Array(node.length).fill(-1), done = new Uint8Array(node.length); cost[start] = 0; let end = -1;
  for (;;) {
    let i = -1; for (let k = 0; k < node.length; k++) if (!done[k] && cost[k] < Infinity && (i < 0 || cost[k] < cost[i])) i = k;
    if (i < 0) return null;
    if (node[i].ring === 0) { end = i; break; }
    done[i] = 1; const n = rings[node[i].ring].length, o = first[node[i].ring], k = i - o;
    const go = (j: number, more: number) => { if (cost[i] + gap(i, j) + more < cost[j]) { cost[j] = cost[i] + gap(i, j) + more; before[j] = i; } };
    go(o + ((k + 1) % n), 0); go(o + ((k + n - 1) % n), 0); for (let j = 0; j < node.length; j++) if (node[j].ring !== node[i].ring && gap(i, j) < 5) go(j, 3);
  }
  const whole = Math.hypot(to[0] - from[0], to[1] - from[1]), u: Pt = [(to[0] - from[0]) / whole, (to[1] - from[1]) / whole], leave: Pt = [from[0] + u[0] * 12, from[1] + u[1] * 12], l = whole - 12;
  const path: Pt[] = []; for (let i = end; i >= 0; i = before[i]) path.unshift(node[i].p);
  // It leaves the bridge a little before its end and swings onto the avenue, instead of turning back to where the avenue begins.
  while (path.length > 2 && Math.hypot(path[0][0] - from[0], path[0][1] - from[1]) < 26) path.shift();
  path.unshift(leave);
  const beyond: Pt = [to[0] + u[0] * 30, to[1] + u[1] * 30], up = (p: Pt, y: number): P3 => [p[0], y, p[1]];
  const turn: P3[] = Array.from({ length: 13 }, (_, k): P3 => { const t = ((k / 12) * 1.5 - 0.75) * Math.PI, r = 17, x = 24 + r * Math.cos(-t), z = r * Math.sin(-t); return [beyond[0] + u[0] * x - u[1] * z, BRIDGE, beyond[1] + u[1] * x + u[0] * z]; });
  let far = 0; const rise = path.map((p, i) => { if (i) far += Math.hypot(p[0] - path[i - 1][0], p[1] - path[i - 1][1]); return up(p, BRIDGE + (OVER - BRIDGE) * Math.min(1, far / 28)); });
  const loop = rings[0], j = end - first[0], round = Array.from({ length: 2 * loop.length + 1 }, (_, k): P3 => up(loop[(j + k) % loop.length], OVER));
  const way = Way.of([up(to, BRIDGE), ...rise, ...round.slice(1), ...[...rise].reverse().slice(1), up(to, BRIDGE), up(beyond, BRIDGE), ...turn, up(beyond, BRIDGE)]).round(4);
  // Two stations on the ring: one in front, one to the left behind it.
  const inRing = (deg: number) => { const t = (deg * Math.PI) / 180; return way.near(Math.cos(t) * 66, Math.sin(t) * 66); }, lap = Math.round(ringLong(loop)), once = [inRing(62), inRing(205)].map((s) => (s > l + far + lap ? s - lap : s)).sort((p, q) => p - q), stations = [...once, ...once.map((s) => s + lap)];
  const table = new Timetable(way, stations, 17, 5), landing = Math.round(l);
  // The bridge is passed twice; the way starts with the crossing towards the city.
  return { way, deck: [Math.round(l), Math.round(l + far + ringLong(loop))], stations: once, table, start: table.when(landing + 4, way) };
}
const ringLong = (p: Pt[]) => p.reduce((s, q, i) => s + Math.hypot(p[(i + 1) % p.length][0] - q[0], p[(i + 1) % p.length][1] - q[1]), 0);

// ---- ferries -------------------------------------------------------------------------------------------------------------------
/** The heads of the two piers in front: x, how wide, and how far out they reach. */
export function piers({ outline, half: [a] }: CityPlan): { x: number; z: number; w: number; d: number }[] {
  const front = (x: number) => { let z = 0; while (within(outline, x, z + 1)) z++; return z; };
  return [[-a * 0.4, 11, 46], [-a * 0.08, 11, 40]].map(([x, w, d]) => ({ x, w, d, z: front(x) + d / 2 - 4 }));
}
/** One round for both ferries: along the heads of both piers, then out across the harbour and back. They are half a round apart. */
export function ferries(plan: CityPlan): { way: Way; table: Timetable } {
  const [p, q] = piers(plan), a = plan.half[0], z = Math.max(p.z + p.d / 2, q.z + q.d / 2) + 5, out = z + 44, y = -3.2;
  const way = Way.of([[p.x - 24, y, z + 3], [p.x - 8, y, z], [p.x + 8, y, z], [q.x - 8, y, z], [q.x + 8, y, z], [q.x + a * 0.3, y, z + 5], [q.x + a * 0.46, y, z + 22], [q.x + a * 0.3, y, out], [(p.x + q.x) / 2, y, out + 4], [p.x - a * 0.22, y, out - 2], [p.x - a * 0.36, y, z + 22]]).round(9);
  return { way, table: new Timetable(way, [way.near(p.x, z), way.near(q.x, z)], 6, 10, 4) };
}
