// A small force-graph renderer in the style of Obsidian's graph view, built to stay quiet on the machine:
//  - the resting graph is built ONCE into GPU geometry; pan/zoom only move the camera (no rebuild);
//  - frames are drawn only while something is animating (a glow, a pulse, a camera move, a drag): when idle, zero frames;
//  - animation-only frames are capped at ~30 fps, user interaction runs at the display rate;
//  - asks the GPU for its low-power mode, and is destroyed (not just hidden) when its pane goes away.
import { forceSimulation, type Simulation } from "d3-force";
import { Application, Container, Graphics, Text, Ticker } from "pixi.js";
import { makeForces } from "./layout";

export interface GNode { id: string; label: string; r: number; color: number; kind?: string; /** Name always shown (hubs, the supervisor). */ pinned?: boolean }
export interface GraphTune { linkDistance?: number | ArrayLike<number>; charge?: number; aspect?: number }
/** `tune` must be the one the layout was computed with, so the live physics keeps the same shape. */
export interface GraphData { nodes: GNode[]; links: [number, number][]; xy: Float32Array; tune?: GraphTune }

export interface GraphTheme {
  edge: number; edgeAlpha: number; label: number; accent: number; fontFamily: string;
}
export const DEFAULT_THEME: GraphTheme = { edge: 0x6f6a8c, edgeAlpha: 0.32, label: 0xe9e7f5, accent: 0xb9a6ff, fontFamily: "Instrument Sans, system-ui, sans-serif" };

export interface GlowOpts {
  color: number; peak?: number;
  /** Stays lit (gently breathing) until released, e.g. while a tool is running. */
  sustain?: boolean;
  /** An expanding ring at the start, so a new touch is easy to spot. */
  ring?: boolean;
  /** Milliseconds at full strength, then `decay` ms fading out. */
  hold?: number; decay?: number;
  /** Always show this node's name while lit. */
  label?: boolean;
}
export interface GlowHandle { release(): void }

interface Glow { i: number; t0: number; o: GlowOpts; releasedAt: number | null }
interface Flow { path: number[]; t0: number; ms: number; color: number }
interface Trail { a: number; b: number; t0: number; ms: number; color: number }
interface SimNode { i: number; x: number; y: number; vx?: number; vy?: number; fx?: number | null; fy?: number | null }

interface View { x: number; y: number; s: number }

const CELL = 24;
const MAX_LABELS = 28;
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const ease = (t: number) => 1 - Math.pow(1 - t, 3);

export class GraphView {
  private app!: Application;
  private world = new Container();
  private edgesG = new Graphics();
  private nodesG = new Graphics();
  private dynG = new Graphics();
  private labelLayer = new Container();
  private labels: Text[] = [];
  private data: GraphData | null = null;
  private xy = new Float32Array(0);
  private adj: number[][] = [];
  private pinned: number[] = [];
  private grid = new Map<number, number[]>();
  private view: View = { x: 0, y: 0, s: 1 };
  private tween: { from: View; to: View; t0: number; ms: number } | null = null;
  private glows: Glow[] = [];
  private flows: Flow[] = [];
  private trails: Trail[] = [];
  private hover = -1;
  private raf = 0;
  private lastFrame = 0;
  private dirtyStatic = false;
  private interacting = false;
  /** A quick effect (travelling pulse, ring) is in flight, so frames run at ~30 fps instead of ~10. */
  private fast = false;
  private destroyed = false;
  private sim: Simulation<SimNode, undefined> | null = null;
  private simNodes: SimNode[] = [];
  private dragging = -1;
  private breathing = false;
  /** True until the user pans or zooms (or the camera follows something): then a resize no longer re-fits. */
  private autoFit = true;
  private ro: ResizeObserver | null = null;
  private reduceMotion = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  private cleanup: (() => void)[] = [];
  /** Frames actually drawn: lets a test or the dev perf readout prove an idle graph draws none. */
  frames = 0;
  /** Called when the user takes the camera (pan, zoom, drag), so auto-follow can step aside. */
  onUserMove: (() => void) | null = null;
  onNodeClick: ((i: number) => void) | null = null;
  onHover: ((i: number) => void) | null = null;

  private constructor(private host: HTMLElement, private theme: GraphTheme, private tune: GraphTune) {}

  static async create(host: HTMLElement, theme: GraphTheme = DEFAULT_THEME, tune: GraphTune = {}): Promise<GraphView> {
    const g = new GraphView(host, theme, tune);
    const app = new Application();
    await app.init({
      width: Math.max(1, host.clientWidth), height: Math.max(1, host.clientHeight),
      backgroundAlpha: 0, antialias: true, autoDensity: true, autoStart: false,
      resolution: Math.min(window.devicePixelRatio || 1, 2), powerPreference: "low-power",
    });
    // We render on demand. Pixi runs THREE 60 fps loops by default (the app ticker, the shared ticker, and an internal
    // system ticker used for texture GC and event polling). An idle loop still forces the browser to composite 60 times a
    // second, which re-blurs every glass panel: measured at ~5% of a core per idle canvas. All three stop here; the system
    // ticker is stepped by hand from our own frame, so GC and the like still happen, only when we draw.
    app.ticker.stop(); Ticker.shared.autoStart = false; Ticker.shared.stop(); Ticker.system.autoStart = false; Ticker.system.stop();
    if (g.destroyed) { app.destroy(true); return g; }
    g.app = app;
    host.appendChild(app.canvas);
    app.canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none;";
    g.world.addChild(g.edgesG, g.nodesG, g.dynG, g.labelLayer);
    app.stage.addChild(g.world);
    g.ro = new ResizeObserver(() => g.resize());
    g.ro.observe(host);
    g.bind();
    (globalThis as { __oniGraphs?: GraphView[] }).__oniGraphs = [...((globalThis as { __oniGraphs?: GraphView[] }).__oniGraphs ?? []), g];  // read by the perf check
    return g;
  }

  // ------------------------------------------------------------------ data

  /** `unfold`: start the nodes bunched up and let the physics open them out to the saved layout (a short, one-off animation). */
  setData(data: GraphData, unfold = false): void {
    this.sim?.stop(); this.sim = null; this.breathing = false;
    this.data = data;
    this.xy = Float32Array.from(data.xy);
    this.adj = data.nodes.map(() => []);
    this.pinned = data.nodes.flatMap((n, i) => (n.pinned ? [i] : []));
    for (const [a, b] of data.links) { this.adj[a].push(b); this.adj[b].push(a); }
    this.glows = []; this.flows = []; this.trails = []; this.hover = -1;
    this.reindex();
    this.dirtyStatic = true;
    this.fit(0);
    if (unfold && !this.reduceMotion && data.nodes.length > 1) {
      const n = data.nodes.length;
      let cx = 0, cy = 0;
      for (let i = 0; i < n; i++) { cx += this.xy[2 * i]; cy += this.xy[2 * i + 1]; }
      cx /= n; cy /= n;
      for (let i = 0; i < n; i++) { this.xy[2 * i] = cx + (this.xy[2 * i] - cx) * 0.35; this.xy[2 * i + 1] = cy + (this.xy[2 * i + 1] - cy) * 0.35; }
      this.ensureSim().alpha(0.9);
    }
    this.reindex();
    this.request();
  }

  private reindex(): void {
    this.grid.clear();
    for (let i = 0; i < this.xy.length / 2; i++) {
      const k = this.cellKey(Math.floor(this.xy[2 * i] / CELL), Math.floor(this.xy[2 * i + 1] / CELL));
      const bucket = this.grid.get(k);
      if (bucket) bucket.push(i); else this.grid.set(k, [i]);
    }
  }
  private cellKey = (cx: number, cy: number) => (cx + 4096) * 8192 + (cy + 4096);

  private nodeAt(wx: number, wy: number, slack = 3): number {
    if (!this.data) return -1;
    const reach = Math.ceil((8 + slack) / CELL);
    const cx = Math.floor(wx / CELL), cy = Math.floor(wy / CELL);
    let best = -1, bestD = Infinity;
    for (let dx = -reach; dx <= reach; dx++) for (let dy = -reach; dy <= reach; dy++) {
      for (const i of this.grid.get(this.cellKey(cx + dx, cy + dy)) ?? []) {
        const d = Math.hypot(this.xy[2 * i] - wx, this.xy[2 * i + 1] - wy);
        const hit = this.data.nodes[i].r + slack / this.view.s;
        if (d <= hit && d < bestD) { best = i; bestD = d; }
      }
    }
    return best;
  }

  // ------------------------------------------------------------------ camera

  private applyView(): void {
    this.world.position.set(this.view.x, this.view.y);
    this.world.scale.set(this.view.s);
  }

  fit(ms = 0, pad = 28): void {
    if (!this.data || !this.app) return;
    const n = this.xy.length / 2;
    if (n === 0) return;
    // Ignore the outermost 1% on each side: a couple of unlinked notes drifting far away must not shrink everything else.
    const edge = (axis: 0 | 1) => {
      const v = new Float32Array(n);
      for (let i = 0; i < n; i++) v[i] = this.xy[2 * i + axis];
      v.sort();
      const k = n > 50 ? Math.floor(n * 0.01) : 0;
      return [v[k], v[n - 1 - k]] as const;
    };
    const [minx, maxx] = edge(0), [miny, maxy] = edge(1);
    const w = this.app.screen.width, h = this.app.screen.height;
    const s = clamp(Math.min((w - 2 * pad) / Math.max(1, maxx - minx), (h - 2 * pad) / Math.max(1, maxy - miny)), 0.05, 4);
    this.autoFit = true;
    this.goTo({ s, x: w / 2 - ((minx + maxx) / 2) * s, y: h / 2 - ((miny + maxy) / 2) * s }, ms);
  }

  /** Glide the camera so node `i` is centred (zoomed in to at least `minScale`). */
  focus(i: number, minScale = 1.1, ms = 800): void {
    if (!this.data || !this.app) return;
    this.autoFit = false;
    const s = Math.max(this.view.s, minScale);
    this.goTo({ s, x: this.app.screen.width / 2 - this.xy[2 * i] * s, y: this.app.screen.height / 2 - this.xy[2 * i + 1] * s }, ms);
  }

  private goTo(to: View, ms: number): void {
    if (ms <= 0 || this.reduceMotion) { this.view = to; this.tween = null; this.applyView(); this.request(); return; }
    this.tween = { from: { ...this.view }, to, t0: performance.now(), ms };
    this.request();
  }

  private resize(): void {
    if (this.destroyed || !this.app) return;
    const w = Math.max(1, this.host.clientWidth), h = Math.max(1, this.host.clientHeight);
    this.app.renderer.resize(w, h);
    if (this.autoFit) this.fit(0);  // resized (a divider, full screen) and the user hasn't taken the camera: keep the whole graph in view
    this.request();
  }

  // ------------------------------------------------------------------ activity

  glow(i: number, o: GlowOpts): GlowHandle {
    const g: Glow = { i, t0: performance.now(), o, releasedAt: null };
    this.glows.push(g);
    if (o.ring) this.kick(i);
    this.request();
    return { release: () => { if (g.releasedAt === null) { g.releasedAt = performance.now(); this.request(); } } };
  }

  /** A bright dot travelling along `path` (node indexes), lighting the edges it passes. */
  flow(path: number[], color: number, ms = 700): void {
    if (path.length < 2) return;
    this.flows.push({ path, t0: performance.now(), ms: this.reduceMotion ? 1 : ms, color });
    this.request();
  }

  /** A line from one node to another that fades out: the trail of what was read just before. */
  trail(a: number, b: number, color: number, ms = 9000): void {
    if (a === b) return;
    this.trails.push({ a, b, t0: performance.now(), ms, color });
    this.request();
  }

  get activeGlows(): number { return this.glows.length; }

  // ------------------------------------------------------------------ frame loop

  private request(): void {
    if (this.raf || this.destroyed || !this.app) return;
    this.raf = requestAnimationFrame(this.frame);
  }

  private frame = (now: number): void => {
    this.raf = 0;
    if (this.destroyed) return;
    // Tiered frame rate: interaction at the display rate, quick effects (a pulse, a ring, a camera glide)
    // ~30 fps, the slow drift of the physics ~20 fps, slow fades ~10 fps, and a steady glow or an idle graph no frames at all.
    const gap = this.interacting ? 0 : this.tween || this.fast ? 32 : this.simLive() ? 50 : 96;
    if (now - this.lastFrame < gap) { this.request(); return; }
    this.lastFrame = now;
    const physics = this.stepSim();

    let moving = false;
    if (this.tween) {
      const p = clamp((now - this.tween.t0) / this.tween.ms, 0, 1), e = ease(p), { from, to } = this.tween;
      this.view = { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, s: from.s + (to.s - from.s) * e };
      if (p >= 1) this.tween = null; else moving = true;
    }
    this.applyView();
    if (this.dirtyStatic) this.rebuildStatic();
    const animating = this.drawDynamic(now);
    Ticker.system.update(now);
    this.app.renderer.render(this.app.stage);
    this.frames++;
    if (animating || moving || physics || this.interacting) this.request();
  };

  private rebuildStatic(): void {
    const d = this.data;
    this.dirtyStatic = false;
    this.edgesG.clear(); this.nodesG.clear();
    if (!d) return;
    for (const [a, b] of d.links) this.edgesG.moveTo(this.xy[2 * a], this.xy[2 * a + 1]).lineTo(this.xy[2 * b], this.xy[2 * b + 1]);
    this.edgesG.stroke({ width: 1, color: this.theme.edge, alpha: this.theme.edgeAlpha, pixelLine: true });
    const byColor = new Map<number, number[]>();
    d.nodes.forEach((n, i) => { const l = byColor.get(n.color); if (l) l.push(i); else byColor.set(n.color, [i]); });
    for (const [color, ids] of byColor) {
      for (const i of ids) this.nodesG.circle(this.xy[2 * i], this.xy[2 * i + 1], d.nodes[i].r);
      this.nodesG.fill({ color, alpha: 1 });
    }
  }

  /** Redraws the small animated layer. Returns true while anything in it is still moving or fading. */
  private drawDynamic(now: number): boolean {
    const g = this.dynG, d = this.data;
    g.clear();
    const labelFor = new Map<number, { alpha: number; strong: boolean }>();
    const want = (i: number, alpha: number, strong = false) => { const c = labelFor.get(i); if (!c || c.alpha < alpha) labelFor.set(i, { alpha, strong }); };
    if (!d) { this.placeLabels(labelFor); return false; }
    let alive = false;
    this.fast = false;

    // dim the resting graph while something is lit or hovered, so what matters stands out
    const lit = this.glows.length > 0 || this.hover >= 0;
    const baseAlpha = this.hover >= 0 ? 0.2 : lit ? 0.5 : 1;
    this.nodesG.alpha = baseAlpha; this.edgesG.alpha = this.hover >= 0 ? 0.2 : lit ? 0.6 : 1;

    for (const i of this.pinned) want(i, 0.8, true);

    // hover emphasis: the node, its neighbours and the edges between them, in the accent colour
    if (this.hover >= 0) {
      const h = this.hover, hx = this.xy[2 * h], hy = this.xy[2 * h + 1];
      for (const j of this.adj[h]) g.moveTo(hx, hy).lineTo(this.xy[2 * j], this.xy[2 * j + 1]);
      g.stroke({ width: 1, color: this.theme.accent, alpha: 0.85, pixelLine: true });
      for (const j of this.adj[h]) g.circle(this.xy[2 * j], this.xy[2 * j + 1], d.nodes[j].r + 0.6);
      g.fill({ color: this.theme.accent, alpha: 0.75 });
      g.circle(hx, hy, d.nodes[h].r + 1.6).fill({ color: 0xffffff, alpha: 1 });
      want(h, 1, true);
      this.adj[h].slice().sort((a, b) => d.nodes[b].r - d.nodes[a].r).slice(0, 10).forEach((j) => want(j, 0.7));
    }

    // trails of earlier reads, fading
    this.trails = this.trails.filter((t) => now - t.t0 < t.ms);
    for (const t of this.trails) {
      const a = (1 - (now - t.t0) / t.ms) * 0.55;
      g.moveTo(this.xy[2 * t.a], this.xy[2 * t.a + 1]).lineTo(this.xy[2 * t.b], this.xy[2 * t.b + 1]).stroke({ width: 1.4 / this.view.s, color: t.color, alpha: a });
      alive = true;
    }

    // pulses travelling along a path
    this.flows = this.flows.filter((f) => now - f.t0 < f.ms + 350);
    for (const f of this.flows) {
      const p = clamp((now - f.t0) / f.ms, 0, 1), segs = f.path.length - 1, at = p * segs, k = Math.min(segs - 1, Math.floor(at)), u = at - k;
      for (let s = 0; s <= k; s++) {
        const a = f.path[s], b = f.path[s + 1], full = s < k, e = full ? 1 : u;
        const ax = this.xy[2 * a], ay = this.xy[2 * a + 1];
        g.moveTo(ax, ay).lineTo(ax + (this.xy[2 * b] - ax) * e, ay + (this.xy[2 * b + 1] - ay) * e)
          .stroke({ width: 1.6 / this.view.s, color: f.color, alpha: 0.9 * (1 - clamp((now - f.t0 - f.ms) / 350, 0, 1)) });
      }
      if (p < 1) {
        const a = f.path[k], b = f.path[k + 1];
        g.circle(this.xy[2 * a] + (this.xy[2 * b] - this.xy[2 * a]) * u, this.xy[2 * a + 1] + (this.xy[2 * b + 1] - this.xy[2 * a + 1]) * u, 3.2 / this.view.s + 1).fill({ color: 0xffffff, alpha: 1 });
      }
      alive = true; this.fast = true;
    }

    // glows
    const still: Glow[] = [];
    for (const gl of this.glows) {
      const o = gl.o, hold = o.hold ?? 2500, decay = o.decay ?? 6000, age = now - gl.t0;
      let a: number;
      const steady = !!o.sustain && gl.releasedAt === null;
      if (steady) a = 1;  // held lit while the work runs: drawn once, costs nothing until it ends
      else {
        const since = o.sustain ? now - (gl.releasedAt ?? now) : Math.max(0, age - hold);
        a = 1 - clamp(since / decay, 0, 1);
      }
      if (a <= 0.01) continue;
      still.push(gl);
      const x = this.xy[2 * gl.i], y = this.xy[2 * gl.i + 1], r = d.nodes[gl.i].r, peak = o.peak ?? 1;
      g.circle(x, y, r * 4.2).fill({ color: o.color, alpha: a * peak * 0.12 });
      g.circle(x, y, r * 2.4).fill({ color: o.color, alpha: a * peak * 0.3 });
      g.circle(x, y, r + 1.2).fill({ color: 0xffffff, alpha: a * peak });
      g.circle(x, y, r + 0.2).fill({ color: o.color, alpha: a * peak });
      if (o.ring && !this.reduceMotion && age < 1100) {
        const p = age / 1100;
        g.circle(x, y, r * (1.6 + 6 * ease(p))).stroke({ width: 1.5 / this.view.s, color: o.color, alpha: (1 - p) * 0.9 });
        this.fast = true; alive = true;
      }
      if (o.label) want(gl.i, a, true);
      if (!steady) alive = true;
    }
    this.glows = still;
    this.placeLabels(labelFor);
    return alive;
  }

  private placeLabels(want: Map<number, { alpha: number; strong: boolean }>): void {
    const d = this.data;
    // Highest priority first (the lit and named ones), then skip any label that would sit on top of one already placed.
    const ranked = [...want.entries()].sort((a, b) => Number(b[1].strong) - Number(a[1].strong) || b[1].alpha - a[1].alpha);
    const entries: [number, { alpha: number; strong: boolean }][] = [];
    const boxes: { x0: number; x1: number; y0: number; y1: number }[] = [];
    if (d) for (const e of ranked) {
      if (entries.length >= MAX_LABELS) break;
      const n = d.nodes[e[0]], k = e[1].strong ? 1 : 0.9, w = Math.min(n.label.length, 42) * 6.4 * k + 6;
      const sx = this.view.x + this.xy[2 * e[0]] * this.view.s, sy = this.view.y + this.xy[2 * e[0] + 1] * this.view.s + n.r * this.view.s + 4;
      const box = { x0: sx - w / 2, x1: sx + w / 2, y0: sy, y1: sy + 15 };
      if (boxes.some((b) => box.x0 < b.x1 && box.x1 > b.x0 && box.y0 < b.y1 && box.y1 > b.y0)) continue;
      boxes.push(box); entries.push(e);
    }
    while (this.labels.length < entries.length) {
      const t = new Text({ text: "", style: { fontFamily: this.theme.fontFamily, fontSize: 12, fill: this.theme.label, fontWeight: "500" } });
      t.anchor.set(0.5, 0); t.resolution = Math.min(window.devicePixelRatio || 1, 2);
      this.labelLayer.addChild(t); this.labels.push(t);
    }
    this.labels.forEach((t, k) => {
      const e = entries[k];
      if (!e || !d) { t.visible = false; return; }
      const [i, v] = e, n = d.nodes[i];
      t.visible = true; t.text = n.label.length > 42 ? n.label.slice(0, 41) + "…" : n.label; t.alpha = v.alpha;
      t.scale.set(1 / this.view.s * (v.strong ? 1 : 0.9));
      t.position.set(this.xy[2 * i], this.xy[2 * i + 1] + n.r + 4 / this.view.s);
    });
  }

  // ------------------------------------------------------------------ input

  private bind(): void {
    const c = this.app.canvas;
    const local = (e: PointerEvent | WheelEvent) => { const r = c.getBoundingClientRect(); return { px: e.clientX - r.left, py: e.clientY - r.top }; };
    const world = (px: number, py: number) => ({ wx: (px - this.view.x) / this.view.s, wy: (py - this.view.y) / this.view.s });
    let pan: { x: number; y: number; vx: number; vy: number } | null = null;
    let drag = -1, moved = 0, downAt = { x: 0, y: 0 };

    const setHover = (i: number) => {
      if (i === this.hover) return;
      this.hover = i; c.style.cursor = i >= 0 ? "pointer" : "grab"; this.onHover?.(i); this.request();
    };
    const on = <K extends keyof HTMLElementEventMap>(el: HTMLElement | Window, ev: K | string, fn: (e: any) => void, opts?: AddEventListenerOptions) => {
      el.addEventListener(ev, fn, opts); this.cleanup.push(() => el.removeEventListener(ev, fn, opts));
    };

    c.style.cursor = "grab";
    on(c, "pointerdown", (e: PointerEvent) => {
      const { px, py } = local(e), { wx, wy } = world(px, py), i = this.nodeAt(wx, wy);
      downAt = { x: px, y: py }; moved = 0;
      try { c.setPointerCapture(e.pointerId); } catch { /* no capture (synthetic pointer): dragging still works */ }
      if (i >= 0) { drag = i; this.beginDrag(i); } else { pan = { x: px, y: py, vx: this.view.x, vy: this.view.y }; c.style.cursor = "grabbing"; }
      this.interacting = true; this.tween = null; this.autoFit = false; this.onUserMove?.(); this.request();
    });
    on(c, "pointermove", (e: PointerEvent) => {
      const { px, py } = local(e);
      moved = Math.max(moved, Math.hypot(px - downAt.x, py - downAt.y));
      if (drag >= 0) { const { wx, wy } = world(px, py); this.dragTo(wx, wy); }
      else if (pan) { this.view.x = pan.vx + (px - pan.x); this.view.y = pan.vy + (py - pan.y); this.request(); }
      else { const { wx, wy } = world(px, py); setHover(this.nodeAt(wx, wy)); }
    });
    const up = (e: PointerEvent) => {
      if (drag >= 0) { if (moved < 4) this.onNodeClick?.(drag); this.endDrag(); }
      drag = -1; pan = null; this.interacting = false;
      try { c.releasePointerCapture(e.pointerId); } catch { /* nothing was captured */ }
      const { px, py } = local(e), { wx, wy } = world(px, py); c.style.cursor = "grab"; setHover(this.nodeAt(wx, wy)); this.request();
    };
    on(c, "pointerup", up); on(c, "pointercancel", up);
    on(c, "pointerleave", () => { if (drag < 0 && !pan) setHover(-1); });
    on(c, "wheel", (e: WheelEvent) => {
      e.preventDefault();
      const { px, py } = local(e), { wx, wy } = world(px, py);
      const s = clamp(this.view.s * Math.exp(-e.deltaY * 0.0016), 0.05, 10);
      this.view = { s, x: px - wx * s, y: py - wy * s };
      this.tween = null; this.autoFit = false; this.onUserMove?.(); this.request();
    }, { passive: false });
  }

  // ---- physics. The simulation is created lazily and driven BY HAND from the frame loop (its own timer is stopped), so it
  // only ticks when we draw. It runs in three situations: the opening unfold, a drag, and "breathing" while Oni is working
  // (a slow wander plus ripples where it reads). Otherwise it is cooled and the graph draws nothing.
  private ensureSim(): Simulation<SimNode, undefined> {
    if (this.sim) return this.sim;
    const d = this.data!;
    this.simNodes = d.nodes.map((_, k) => ({ i: k, x: this.xy[2 * k], y: this.xy[2 * k + 1], vx: 0, vy: 0 }));
    const f = makeForces(d.links, { ...this.tune, ...d.tune, radius: d.nodes.map((n) => n.r) });
    const drift = () => {
      if (!this.breathing) return;
      const t = performance.now(), k = 0.11;
      for (const n of this.simNodes) {
        n.vx = (n.vx ?? 0) + Math.cos(t * 0.0006 + n.i * 1.713) * k;
        n.vy = (n.vy ?? 0) + Math.sin(t * 0.0007 + n.i * 2.399) * k;
      }
    };
    this.sim = forceSimulation<SimNode>(this.simNodes).stop().alpha(0).alphaDecay(0.045).velocityDecay(0.42)
      .force("link", f.link as never).force("charge", f.charge as never).force("x", f.x as never).force("y", f.y as never)
      .force("collide", f.collide as never).force("drift", drift as never);
    return this.sim;
  }

  private simLive(): boolean {
    const s = this.sim;
    return s !== null && (s.alphaTarget() > 0 || s.alpha() > s.alphaMin());
  }

  /** One physics step, if the simulation is awake. Returns true while it still needs more frames. */
  private stepSim(): boolean {
    const s = this.sim;
    if (!s || !this.simLive()) return false;
    s.tick();
    for (const n of this.simNodes) { this.xy[2 * n.i] = n.x; this.xy[2 * n.i + 1] = n.y; }
    this.dirtyStatic = true;
    if (!this.simLive()) this.reindex();  // it just cooled: refresh the hit-test grid once
    return true;
  }

  /** While true, the graph drifts gently (Oni is working). Turning it off lets the simulation cool and the graph go still. */
  breathe(on: boolean): void {
    if (!this.data || this.reduceMotion || on === this.breathing) return;
    this.breathing = on;
    const s = this.ensureSim();
    s.alphaTarget(on ? 0.05 : 0);
    if (on && s.alpha() < 0.05) s.alpha(0.05);
    this.request();
  }

  /** A ripple: the neighbours of node `i` are shoved outward and the graph springs back. */
  kick(i: number): void {
    if (!this.data || this.reduceMotion) return;
    const s = this.ensureSim(), n = this.simNodes[i];
    for (const j of this.adj[i]) {
      const m = this.simNodes[j], dx = m.x - n.x, dy = m.y - n.y, d = Math.hypot(dx, dy) || 1;
      m.vx = (m.vx ?? 0) + (dx / d) * 5; m.vy = (m.vy ?? 0) + (dy / d) * 5;
    }
    n.vx = (n.vx ?? 0) * 0.2; n.vy = (n.vy ?? 0) * 0.2;
    if (s.alpha() < 0.35) s.alpha(0.35);
    this.request();
  }

  private beginDrag(i: number): void {
    if (!this.data) return;
    const s = this.ensureSim();
    this.dragging = i;
    const n = this.simNodes[i]; n.fx = n.x; n.fy = n.y;
    s.alphaTarget(0.25);
    if (s.alpha() < 0.25) s.alpha(0.25);
  }
  private dragTo(wx: number, wy: number): void {
    const n = this.simNodes[this.dragging];
    if (n) { n.fx = wx; n.fy = wy; this.request(); }
  }
  private endDrag(): void {
    this.sim?.alphaTarget(this.breathing ? 0.05 : 0);
    this.simNodes.forEach((n) => { n.fx = null; n.fy = null; });
    this.dragging = -1;
    this.request();
  }

  /** A copy of the current node positions (x,y pairs), for tests and the perf readout. */
  positions(): Float32Array { return Float32Array.from(this.xy); }

  // ------------------------------------------------------------------ teardown

  destroy(): void {
    this.destroyed = true;
    const all = (globalThis as { __oniGraphs?: GraphView[] }).__oniGraphs;
    if (all) (globalThis as { __oniGraphs?: GraphView[] }).__oniGraphs = all.filter((v) => v !== this);
    if (this.raf) cancelAnimationFrame(this.raf);
    this.sim?.stop(); this.ro?.disconnect();
    this.cleanup.forEach((f) => f());
    if (this.app) this.app.destroy(true, { children: true });
  }
}
