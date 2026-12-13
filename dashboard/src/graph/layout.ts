// Force-directed layout, computed ONCE per graph and cached, so a resting graph costs no CPU.
// Pure (no DOM): it runs in a Web Worker in the app and directly in tests.
import { forceCenter, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, type SimulationNodeDatum } from "d3-force";

export interface LayoutInput {
  n: number;
  links: [number, number][];
  /** Previous x,y pairs (length 2n) to start from, so an edited vault drifts instead of reshuffling. NaN = unknown. */
  seed?: ArrayLike<number> | null;
  /** Per-node radius, used to keep circles from overlapping. */
  radius?: ArrayLike<number> | null;
  /** One distance for every link, or one per link (same order as `links`). */
  linkDistance?: number | ArrayLike<number>;
  charge?: number;
  /** Pane height / width: the centring pull is weaker along the long side, so the graph grows to fill the pane instead of leaving bands of empty space. */
  aspect?: number;
  iterations?: number;
}

interface N extends SimulationNodeDatum { i: number }

/** Same forces for the one-off layout and the live drag simulation, so a dragged node behaves like the laid-out graph. */
export function makeForces(links: [number, number][], o: Pick<LayoutInput, "linkDistance" | "charge" | "radius" | "aspect">) {
  const a = Math.min(2.5, Math.max(0.4, o.aspect ?? 1)), pull = 0.03;
  const perLink = typeof o.linkDistance === "object" ? o.linkDistance : null;
  const distance = typeof o.linkDistance === "number" ? o.linkDistance : perLink ? Math.max(...Array.from(perLink)) : 34;
  return {
    link: forceLink<N, { source: number | N; target: number | N }>(links.map(([s, t]) => ({ source: s, target: t })))
      .id((d) => d.i).distance(perLink ? (_l, i) => perLink[i] : distance).strength(0.5),
    charge: forceManyBody<N>().strength(o.charge ?? -48).distanceMax(distance * 12).theta(0.9),
    center: forceCenter<N>(0, 0).strength(0.05),
    x: forceX<N>(0).strength(a < 1 ? pull * a * a * a : pull),
    y: forceY<N>(0).strength(a > 1 ? pull / (a * a * a) : pull),
    collide: forceCollide<N>((d) => (o.radius ? o.radius[d.i] : 2) + 1.2).iterations(1),
  };
}

export function runLayout(input: LayoutInput): Float32Array {
  const { n, links, seed } = input;
  const nodes: N[] = Array.from({ length: n }, (_, i) => ({ i }));
  // Known nodes keep their old spot; new ones start near a linked, already placed neighbour (or on a phyllotaxis spiral).
  const placed = new Array<boolean>(n).fill(false);
  if (seed) {
    for (let i = 0; i < n; i++) {
      const x = seed[2 * i], y = seed[2 * i + 1];
      if (Number.isFinite(x) && Number.isFinite(y)) { nodes[i].x = x; nodes[i].y = y; placed[i] = true; }
    }
  }
  const spiral = (i: number) => { const r = 10 * Math.sqrt(i + 0.5), a = i * Math.PI * (3 - Math.sqrt(5)); return [r * Math.cos(a), r * Math.sin(a)]; };
  for (let i = 0; i < n; i++) if (!placed[i]) { [nodes[i].x, nodes[i].y] = spiral(i); }
  if (seed) for (const [a, b] of links) {
    if (!placed[a] && placed[b]) { nodes[a].x = nodes[b].x! + (a % 7) - 3; nodes[a].y = nodes[b].y! + (a % 5) - 2; }
    else if (!placed[b] && placed[a]) { nodes[b].x = nodes[a].x! + (b % 7) - 3; nodes[b].y = nodes[a].y! + (b % 5) - 2; }
  }

  const f = makeForces(links, input);
  const sim = forceSimulation<N>(nodes).stop().alphaDecay(0).velocityDecay(0.4)
    .force("link", f.link).force("charge", f.charge).force("center", f.center)
    .force("x", f.x).force("y", f.y).force("collide", f.collide);
  const iterations = input.iterations ?? (seed ? 120 : 320);
  for (let k = 0; k < iterations; k++) { sim.alpha(Math.max(0.02, 1 - k / iterations) * (seed ? 0.4 : 1)); sim.tick(); }
  const out = new Float32Array(2 * n);
  for (let i = 0; i < n; i++) { out[2 * i] = nodes[i].x ?? 0; out[2 * i + 1] = nodes[i].y ?? 0; }
  return out;
}
