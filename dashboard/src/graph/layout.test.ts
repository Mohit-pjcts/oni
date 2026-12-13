import { describe, expect, it } from "vitest";
import { runLayout } from "./layout";

const ring = (n: number): [number, number][] => Array.from({ length: n }, (_, i) => [i, (i + 1) % n]);

describe("runLayout", () => {
  it("is finite, deterministic, and keeps linked nodes closer than unlinked ones", () => {
    const links = ring(40);
    const a = runLayout({ n: 40, links });
    const b = runLayout({ n: 40, links });
    expect([...a].every(Number.isFinite)).toBe(true);
    expect(Array.from(a)).toEqual(Array.from(b));
    const d = (x: Float32Array, i: number, j: number) => Math.hypot(x[2 * i] - x[2 * j], x[2 * i + 1] - x[2 * j + 1]);
    const linked = links.reduce((s, [i, j]) => s + d(a, i, j), 0) / links.length;
    const opposite = Array.from({ length: 40 }, (_, i) => d(a, i, (i + 20) % 40)).reduce((s, v) => s + v, 0) / 40;
    expect(linked).toBeLessThan(opposite);
  });

  it("starts from a seed so an edited graph drifts instead of reshuffling", () => {
    const first = runLayout({ n: 30, links: ring(30) });
    const seed = Float32Array.from({ length: 62 }, (_, k) => (k < 60 ? first[k] : NaN)); // two brand-new nodes
    const next = runLayout({ n: 31 + 0, links: [...ring(30), [30, 0]], seed: seed.slice(0, 62) });
    const moved = Array.from({ length: 30 }, (_, i) => Math.hypot(next[2 * i] - first[2 * i], next[2 * i + 1] - first[2 * i + 1]));
    const spread = Math.max(...Array.from(first)) - Math.min(...Array.from(first));
    expect(moved.reduce((s, v) => s + v, 0) / 30).toBeLessThan(spread * 0.5);
    expect(next.length).toBe(62);
  });

  it("grows along the long side of the pane (wide pane -> wider graph, tall pane -> taller)", () => {
    // a loose cloud (no links) is shaped by the centring pull alone
    const spread = (xy: Float32Array, axis: 0 | 1) => { const v = Array.from({ length: xy.length / 2 }, (_, i) => xy[2 * i + axis]); return Math.max(...v) - Math.min(...v); };
    const wide = runLayout({ n: 80, links: [], aspect: 0.5 }), tall = runLayout({ n: 80, links: [], aspect: 2 });
    expect(spread(wide, 0) / spread(wide, 1)).toBeGreaterThan(spread(tall, 0) / spread(tall, 1));
  });

  it("handles no links and no nodes", () => {
    expect(runLayout({ n: 0, links: [] }).length).toBe(0);
    expect([...runLayout({ n: 5, links: [] })].every(Number.isFinite)).toBe(true);
  });
});
