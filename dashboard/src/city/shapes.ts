// The solids the city is made of, as plain triangles: five families of houses in a unit box, and the ten towers of downtown in metres.
import { BufferAttribute, BufferGeometry } from "three";
import type { Family, Pt } from "./plan";

/** Collects upright solids and hands them over as one geometry with flat faces. */
export class Solid {
  private at: number[] = []; private n: number[] = []; private c: number[] = [];
  constructor(private shade = 1) {}
  tint(shade: number) { this.shade = shade; return this; }
  private tri(a: number[], b: number[], c: number[], n: number[]) { this.at.push(...a, ...b, ...c); for (let i = 0; i < 3; i++) { this.n.push(...n); this.c.push(this.shade, this.shade, this.shade); } }
  /** An upright solid over a shape every corner of which can be seen from its middle; `lean` makes the top smaller. */
  prism(p: readonly Pt[], y0: number, y1: number, lean = 1) {
    const mx = p.reduce((s, q) => s + q[0], 0) / p.length, mz = p.reduce((s, q) => s + q[1], 0) / p.length, up = (q: Pt): [number, number] => [mx + (q[0] - mx) * lean, mz + (q[1] - mz) * lean];
    for (let i = 0; i < p.length; i++) {
      const a = p[i], b = p[(i + 1) % p.length], l = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1, n = [(b[1] - a[1]) / l, 0, -(b[0] - a[0]) / l], [ax, az] = up(a), [bx, bz] = up(b);
      this.tri([a[0], y0, a[1]], [ax, y1, az], [b[0], y0, b[1]], n); this.tri([b[0], y0, b[1]], [ax, y1, az], [bx, y1, bz], n);
      this.tri([mx, y1, mz], [bx, y1, bz], [ax, y1, az], [0, 1, 0]);
    }
    return this;
  }
  box(x: number, z: number, w: number, d: number, y0: number, y1: number, turn = 0) {
    const c = Math.cos(turn), s = Math.sin(turn);
    return this.prism([[-w / 2, -d / 2], [w / 2, -d / 2], [w / 2, d / 2], [-w / 2, d / 2]].map(([u, v]): Pt => [x + u * c - v * s, z + u * s + v * c]), y0, y1);
  }
  round(x: number, z: number, r: number, y0: number, y1: number, sides = 20, lean = 1, squash = 1) {
    return this.prism(Array.from({ length: sides }, (_, i): Pt => { const t = ((i + 0.5) / sides) * 2 * Math.PI; return [x + Math.cos(t) * r, z + Math.sin(t) * r * squash]; }), y0, y1, lean);
  }
  done(): BufferGeometry {
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(new Float32Array(this.at), 3));
    g.setAttribute("normal", new BufferAttribute(new Float32Array(this.n), 3));
    g.setAttribute("color", new BufferAttribute(new Float32Array(this.c), 3));
    return g;
  }
}

export const FAMILIES: Record<Family, () => BufferGeometry> = {
  slim: () => new Solid().box(0, 0, 1, 1, 0, 0.95).box(-0.1, -0.08, 0.56, 0.56, 0.95, 1).done(),
  stepped: () => new Solid().box(0, 0, 1, 1, 0, 0.52).box(-0.06, -0.07, 0.8, 0.78, 0.52, 0.8).box(-0.12, -0.13, 0.54, 0.52, 0.8, 1).done(),
  court: () => new Solid().box(0, -0.35, 1, 0.3, 0, 1).box(-0.35, 0.15, 0.3, 0.7, 0, 0.84).box(0.35, 0.15, 0.3, 0.7, 0, 0.84).box(0, 0.36, 0.4, 0.28, 0, 0.62).done(),
  terrace: () => new Solid().box(0, -0.33, 1, 0.34, 0, 1).box(0, 0, 1, 0.32, 0, 0.72).box(0, 0.33, 1, 0.34, 0, 0.45).done(),
  low: () => new Solid().box(0, 0, 1, 1, 0, 0.78).box(0.14, -0.12, 0.5, 0.56, 0.78, 1).done(),
};

export interface Tower { key: string; label: string; groups: string[]; x: number; z: number; /** where its name goes first: see labels.ts */ first: number; top: number; /** how far from its middle the roof is that Oni's marker stands on */ mark?: number; r: number; build: (s: Solid) => Solid }

/** Downtown: ten towers around a square, low in front and high behind, so that none stands in another's way. */
export const TOWERS: Tower[] = [
  { key: "codex", label: "Codex", groups: ["codex"], x: -60, z: -16, first: 4, top: 46, r: 10,  // a stepped pyramid
    build: (s) => s.box(0, 0, 19, 19, 0, 12).box(0, 0, 15, 15, 12, 24).box(0, 0, 11, 11, 24, 35).box(0, 0, 6.5, 6.5, 35, 42).box(0, 0, 2.5, 2.5, 42, 46) },
  { key: "google", label: "Gmail & Google", groups: ["google"], x: -31, z: -43, first: 0, top: 58, mark: -7.4, r: 11,  // twins with a bridge between them
    build: (s) => s.box(0, 0, 25, 12, 0, 6).box(-7.4, 0, 9, 9.5, 6, 58).box(7.4, 0, 9, 9.5, 6, 52).box(0, 0, 7, 4.5, 33, 37) },
  { key: "web", label: "The web", groups: ["researcher"], x: 1, z: -47, first: 0, top: 54, r: 9,  // round, with a dome
    build: (s) => s.round(0, 0, 10.5, 0, 5, 24).round(0, 0, 8.2, 5, 44, 24).round(0, 0, 8.2, 44, 48.5, 24, 0.8).round(0, 0, 6.56, 48.5, 51.5, 24, 0.62).round(0, 0, 4.07, 51.5, 53.2, 24, 0.2) },
  { key: "mac", label: "Mac apps", groups: ["mac"], x: 33, z: -43, first: 0, top: 48, r: 10,  // two thin slabs, one behind the other
    build: (s) => s.box(0, 0, 21, 17, 0, 4).box(-1.5, -4.6, 17, 6.4, 4, 48).box(2, 3.6, 17, 6.4, 4, 39) },
  { key: "calendar", label: "Calendar", groups: ["schedule", "task"], x: -62, z: 20, first: 4, top: 33, r: 10,  // a broad slab on legs
    build: (s) => { for (const x of [-9, -3, 3, 9]) s.box(x, 0, 1.6, 8.5, 0, 6); return s.box(0, 0, 21, 9.5, 6, 33); } },
  { key: "runpod", label: "RunPod", groups: ["runpod", "runpod_volume"], x: 60, z: -16, first: 3, top: 36, r: 9,  // eight sides, narrowing
    build: (s) => s.round(0, 0, 10, 0, 12, 8).round(0, 0, 8.4, 12, 25, 8).round(0, 0, 6.8, 25, 36, 8) },
  { key: "files", label: "Files & shell", groups: ["builtin", "own_code"], x: -35, z: 48, first: 5, top: 27, r: 9,  // drawers, pulled out by turns
    build: (s) => s.box(0, 0, 15, 13, 0, 6.6).box(2.2, 1, 15, 13, 6.6, 13.2).box(-1.4, -0.8, 15, 13, 13.2, 19.8).box(1.2, 0.6, 15, 13, 19.8, 26.4) },
  { key: "voice", label: "Voice & sound", groups: ["elevenlabs"], x: 0, z: 54, first: 5, top: 25, r: 9,  // five blades, high and low like a sound
    build: (s) => { [11, 19, 25, 16, 21].forEach((h, i) => s.box((i - 2) * 3.9, 0, 2.7, 11, 0, h)); return s; } },
  { key: "screens", label: "Screens", groups: ["stage", "phone"], x: 62, z: 20, first: 3, top: 24, r: 9,  // one wide screen and one small
    build: (s) => s.box(0, 0, 21, 11, 0, 3).box(-2.6, -1.6, 14.5, 3.4, 3, 24).box(7.6, 2, 4.6, 3, 3, 14.5) },
  { key: "desk", label: "Oni's desk", groups: ["vault", "conversation", "board", "misc"], x: 35, z: 48, first: 5, top: 27, r: 9,  // a gate
    build: (s) => s.box(-6.2, 0, 4.6, 11, 0, 20).box(6.2, 0, 4.6, 11, 0, 20).box(0, 0, 17, 11, 20, 27) },
];
