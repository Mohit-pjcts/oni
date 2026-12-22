// The map under everything: relief, notes and harbours on the GPU, names as DOM text on top (crisp, selectable by keyboard).
//  - places never drift: a map whose towns move is not a map. Only the camera moves, so a camera frame is one transform;
//  - frames are drawn only while the camera travels or a hand is on it. At rest: zero frames;
//  - a flight runs at the display rate, because 30 fps over a full window is visible as judder.
import { Application, Container, Graphics, Sprite, Texture, Ticker } from "pixi.js";
import type { Box, Relief } from "./atlas";

export interface MapNode { id: string; label: string; kind: "note" | "home" | "port" | "tool"; r: number; /** For a port on the north or south coast: how far out its name goes, past its piers. */ out?: number }
export interface Territory { id: string; label: string; space: string | null; nodes: number[] }
export interface World { nodes: MapNode[]; xy: Float32Array; links: [number, number][]; piers: [number, number][]; territories: Territory[]; relief: Relief; box: Box }
export interface MapTheme { land: string[]; contour: number; contourAlpha: number; coast: number; link: number; linkAlpha: number; node: number; port: number }
export interface Insets { top: number; right: number; bottom: number; left: number }
interface View { x: number; y: number; s: number }
interface Name {
  /** Made when the name is first shown: a Vault of thousands would otherwise put thousands of hidden words in the page. */
  el: HTMLElement | null; make: () => HTMLElement; w: number; h: number; at: () => [number, number]; rank: number; when: (zoom: number) => boolean; on: boolean; below: number;
  /** A territory's extent on the map: a name that fits inside goes there, where it cannot be taken for a neighbour's. */
  land?: Box;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const MAX_NAMES = 60;

export class MapView {
  private app!: Application;
  private root = new Container();
  private land = new Container();
  private lines = new Graphics();
  private dots = new Graphics();
  private world: World | null = null;
  private view: View = { x: 0, y: 0, s: 1 };
  private insets: Insets = { top: 0, right: 0, bottom: 0, left: 0 };
  private flight: { from: View; to: View; t0: number; ms: number; lift: number } | null = null;
  private names: Name[] = [];
  private lit = new Set<number>();
  private hover = -1;
  private hoverName: HTMLElement;
  private raf = 0;
  private hand = false;
  private stale = false;
  private gone = false;
  private whole = 1;
  /** True until someone takes the camera: a resize then keeps the whole map in view. */
  private resting = true;
  private ro: ResizeObserver | null = null;
  private cleanup: (() => void)[] = [];
  private calm = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  frames = 0;
  /** The time between drawn frames of the current flight, read by the performance check. */
  gaps: number[] = [];
  private last = 0;
  onView: (() => void) | null = null;
  onHand: (() => void) | null = null;
  onNote: ((i: number) => void) | null = null;
  onTerritory: ((t: Territory) => void) | null = null;

  private constructor(private nameLayer: HTMLElement, private theme: MapTheme) {
    this.hoverName = document.createElement("span");
    this.hoverName.className = "map-name map-name-hover";
    nameLayer.appendChild(this.hoverName);
  }

  static async create(host: HTMLElement, nameLayer: HTMLElement, theme: MapTheme): Promise<MapView> {
    const m = new MapView(nameLayer, theme);
    const app = new Application();
    await app.init({ width: Math.max(1, host.clientWidth), height: Math.max(1, host.clientHeight), backgroundAlpha: 0, antialias: true, autoDensity: true,
                     autoStart: false, resolution: Math.min(window.devicePixelRatio || 1, 2), powerPreference: "low-power" });
    // Pixi keeps three 60 fps loops running by default. All stop here; the system one is stepped by hand from our own frame.
    app.ticker.stop(); Ticker.shared.autoStart = false; Ticker.shared.stop(); Ticker.system.autoStart = false; Ticker.system.stop();
    if (m.gone) { app.destroy(true); return m; }
    m.app = app;
    host.appendChild(app.canvas);
    app.canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none;cursor:grab";
    app.canvas.setAttribute("aria-hidden", "true");
    m.root.addChild(m.land, m.lines, m.dots);
    app.stage.addChild(m.root);
    m.ro = new ResizeObserver(() => { app.renderer.resize(Math.max(1, host.clientWidth), Math.max(1, host.clientHeight)); if (m.resting) m.overview(0); else m.request(); });
    m.ro.observe(host);
    m.bind();
    (globalThis as { __oniMap?: MapView }).__oniMap = m;
    return m;
  }

  // ---- what is drawn -----------------------------------------------------------------------------------------------

  setWorld(world: World): void {
    const first = !this.world;
    this.world = world; this.stale = true; this.lit.clear(); this.hover = -1;
    this.makeNames();
    if (first || this.resting) this.overview(0);
    this.request();
  }

  setTheme(theme: MapTheme): void { this.theme = theme; this.stale = true; this.request(); }

  /** The part of the window the conversation leaves free. The camera frames everything inside it. */
  setInsets(i: Insets): void {
    if ((["top", "right", "bottom", "left"] as const).every((k) => Math.abs(i[k] - this.insets[k]) < 1)) return;
    this.insets = i;
    if (this.resting) this.overview(this.frames > 2 ? 500 : 0);
  }

  /** Places Oni is at or has been this turn, the present one first: their names win over the others. */
  light(nodes: Iterable<number>): void { this.lit = new Set(nodes); this.request(); }

  private rebuild(): void {
    const w = this.world!, t = this.theme;
    this.stale = false;
    for (const c of this.land.removeChildren()) c.destroy({ texture: true, textureSource: true });
    const { box, levels } = w.relief, width = box.x1 - box.x0, height = box.y1 - box.y0;
    const k = Math.min(3, 2400 / Math.max(width, height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.ceil(width * k); canvas.height = Math.ceil(height * k);
    const g = canvas.getContext("2d");
    if (g) {
      levels.forEach((rings, l) => {
        g.beginPath();
        for (const r of rings) { for (let i = 0; i < r.length; i += 2) g[i ? "lineTo" : "moveTo"]((r[i] - box.x0) * k, (r[i + 1] - box.y0) * k); g.closePath(); }
        g.fillStyle = t.land[l]; g.fill("evenodd");
      });
      const s = new Sprite(Texture.from(canvas));
      s.position.set(box.x0, box.y0); s.width = width; s.height = height;
      this.land.addChild(s);
    }
    const trace = (rings: Float32Array[]) => { for (const r of rings) { this.lines.moveTo(r[0], r[1]); for (let i = 2; i < r.length; i += 2) this.lines.lineTo(r[i], r[i + 1]); this.lines.lineTo(r[0], r[1]); } };
    this.lines.clear();
    levels.forEach((rings, l) => { if (l && l % 4) trace(rings); });
    this.lines.stroke({ width: 0.5, color: t.contour, alpha: t.contourAlpha });
    levels.forEach((rings, l) => { if (l && l % 4 === 0) trace(rings); });  // every fourth line is drawn heavier, as on any survey map
    this.lines.stroke({ width: 1, color: t.contour, alpha: t.contourAlpha * 1.25 });
    if (levels[0]) { trace(levels[0]); this.lines.stroke({ width: 1.1, color: t.coast, alpha: 1 }); }
    const xy = w.xy, line = (a: number, b: number) => this.lines.moveTo(xy[2 * a], xy[2 * a + 1]).lineTo(xy[2 * b], xy[2 * b + 1]);
    const home = new Map(w.territories.flatMap((x, g) => x.nodes.map((i) => [i, g] as const)));
    for (const near of [true, false]) {  // links inside a territory, then the fainter long ones between them
      const some = w.links.filter(([a, b]) => (home.get(a) === home.get(b)) === near);
      if (some.length) { for (const [a, b] of some) line(a, b); this.lines.stroke({ width: 0.55, color: t.link, alpha: t.linkAlpha * (near ? 1 : 0.45) }); }
    }
    if (w.piers.length) { for (const [a, b] of w.piers) line(a, b); this.lines.stroke({ width: 0.6, color: t.port, alpha: 0.45 }); }
    this.dots.clear();
    const each = (kind: MapNode["kind"], draw: (x: number, y: number, r: number) => void) => w.nodes.forEach((n, i) => { if (n.kind === kind) draw(xy[2 * i], xy[2 * i + 1], n.r); });
    each("note", (x, y, r) => this.dots.circle(x, y, r)); this.dots.fill({ color: t.node });
    each("tool", (x, y, r) => this.dots.circle(x, y, r)); this.dots.fill({ color: t.port, alpha: 0.75 });
    each("home", (x, y, r) => { this.dots.circle(x, y, r).stroke({ width: 1.3, color: t.node }); this.dots.circle(x, y, r * 0.38).fill({ color: t.node }); });
    each("port", (x, y, r) => this.dots.rect(x - r, y - r, 2 * r, 2 * r).fill({ color: t.port }));
  }

  // ---- names --------------------------------------------------------------------------------------------------------

  private makeNames(): void {
    for (const n of this.names) n.el?.remove();
    this.names = [];
    const w = this.world!, xy = w.xy;
    const add = (tag: "button" | "span", cls: string, text: string, width: number, height: number, rest: Omit<Name, "el" | "w" | "h" | "on" | "make">) => {
      const make = () => {
        const el = document.createElement(tag);
        el.className = `map-name ${cls}`; el.textContent = text;
        this.nameLayer.appendChild(el);
        return el;
      };
      const name: Name = { el: null, make, w: width, h: height, on: false, ...rest };
      this.names.push(name);
      return name;
    };
    for (const t of w.territories) {
      const land = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
      let x = 0;
      for (const i of t.nodes) {
        x += xy[2 * i] / t.nodes.length;
        land.x0 = Math.min(land.x0, xy[2 * i]); land.x1 = Math.max(land.x1, xy[2 * i]); land.y0 = Math.min(land.y0, xy[2 * i + 1]); land.y1 = Math.max(land.y1, xy[2 * i + 1]);
      }
      // Above its northernmost note, clear of the dots.
      const name = add("button", "map-territory", t.label, t.label.length * 9.4 + 10, 20, { at: () => [x, land.y0], rank: 1000 + t.nodes.length, when: () => true, below: -23, land });
      const el = name.el = name.make() as HTMLButtonElement;  // made at once: the keyboard reaches them whether or not they are in view
      el.type = "button";
      if (t.space) { el.setAttribute("aria-label", `Show ${t.space} only`); el.addEventListener("click", () => this.onTerritory?.(t)); }
      else el.disabled = true;
    }
    w.nodes.forEach((n, i) => {
      const at = (): [number, number] => [xy[2 * i], xy[2 * i + 1]];
      if (n.kind === "port") add("span", "map-port", n.label, n.label.length * 6.3 + 6, 16, { at: () => [at()[0], at()[1] + (n.out ?? 0)], rank: 500, when: () => true, below: !n.out ? 7 : n.out < 0 ? -18 : 2 });
      else if (n.kind === "note") add("span", "map-note", n.label, n.label.length * 6 + 8, 16, { at, rank: n.r, when: (z) => z > 1.55, below: 8 });
    });
  }

  private placeNames(): void {
    const { x: vx, y: vy, s } = this.view, W = this.app.screen.width, H = this.app.screen.height, zoom = s / this.whole;
    const taken: [number, number, number, number][] = [];
    const order = new Map([...this.lit].map((i, k) => [i, k] as const)), nodeOf = this.nodeOf, turn = (n: Name) => { const i = nodeOf.get(n); return i === undefined ? Infinity : order.get(i) ?? Infinity; };
    // Off-screen names are dropped before the sort: on a big Vault that is nearly all of them.
    const near = (n: Name) => { const [x, y] = n.at(); return n.land || (vx + x * s > -40 && vx + x * s < W + 40 && vy + y * s > -40 && vy + y * s < H + 40); };
    const ranked = this.names.filter(near).map((n) => { const k = turn(n); return { n, k, lit: k < Infinity }; }).filter(({ n, lit }) => lit || n.when(zoom)).sort((a, b) => (a.k === b.k ? 0 : a.k - b.k) || b.n.rank - a.n.rank);
    const show = new Set<Name>(), xy = this.world!.xy, dots: number[] = [];
    if (zoom > 1.55) for (let i = 0; i < xy.length; i += 2) { const x = vx + xy[i] * s, y = vy + xy[i + 1] * s; if (x > 0 && y > 0 && x < W && y < H) dots.push(x, y); }
    const covers = (b: number[]) => { for (let i = 0; i < dots.length; i += 2) if (dots[i] > b[0] - 3 && dots[i] < b[2] + 3 && dots[i + 1] > b[1] && dots[i + 1] < b[3] + 2) return true; return false; };
    for (const { n, lit } of ranked) {
      if (show.size >= MAX_NAMES) break;
      const [wx, wy] = n.at(), x = vx + wx * s;
      let y = vy + wy * s + n.below;
      const land = n.land, inside = !!land && (land.x1 - land.x0) * s > n.w * 0.8 && (land.y1 - land.y0) * s > n.h * 2.4;
      if (inside) y = vy + ((land!.y0 + land!.y1) / 2) * s - n.h / 2;
      if (x < -40 || y < this.insets.top - 8 || x > W + 40 || y > H + 20) continue;
      const boxAt = (top: number): [number, number, number, number] => [x - n.w / 2, top, x + n.w / 2, top + n.h];
      const clash = (o: number[], b: number[]) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1];
      let b = boxAt(y);
      if (land && taken.some((o) => clash(o, b))) { y = vy + (inside ? land.y0 : land.y1) * s + (inside ? n.below : 4); b = boxAt(y); }
      if (taken.some((o) => clash(o, b))) {
        if (!lit) continue;
        y = vy + wy * s - n.h - 13; b = boxAt(y);  // a visited place whose name has no room below has it above, or lets the number speak
        if (taken.some((o) => clash(o, b))) continue;
      }
      if (!lit && n.rank < 100 && covers(b)) continue;  // a name never hides another note
      taken.push(b); show.add(n);
      n.el ??= n.make();
      n.el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translateX(-50%)`;
      n.el.classList.toggle("is-lit", lit);
    }
    for (const n of this.names) if (n.on !== show.has(n)) { n.on = !n.on; n.el?.classList.toggle("is-on", n.on); }
    if (this.hover >= 0) {
      const [x, y] = this.project(this.hover);
      this.hoverName.style.transform = `translate(${x.toFixed(1)}px, ${(y + 9).toFixed(1)}px) translateX(-50%)`;
    }
  }
  private get nodeOf(): Map<Name, number> {
    if (this.nodeCache?.names !== this.names) {
      const map = new Map<Name, number>(), named = this.world!.nodes.flatMap((n, i) => (n.kind === "port" || n.kind === "note" ? [i] : []));
      this.names.slice(this.world!.territories.length).forEach((n, k) => map.set(n, named[k]));
      this.nodeCache = { names: this.names, map };
    }
    return this.nodeCache!.map;
  }
  private nodeCache: { names: Name[]; map: Map<Name, number> } | null = null;

  /** Where a place is in the window right now (CSS pixels). */
  project(i: number): [number, number] {
    const xy = this.world?.xy;
    return xy ? [this.view.x + xy[2 * i] * this.view.s, this.view.y + xy[2 * i + 1] * this.view.s] : [0, 0];
  }

  // ---- camera -------------------------------------------------------------------------------------------------------

  private free() {
    const i = this.insets, w = Math.max(80, this.app.screen.width - i.left - i.right), h = Math.max(80, this.app.screen.height - i.top - i.bottom);
    return { x: i.left, y: i.top, w, h, cx: i.left + w / 2, cy: i.top + h / 2 };
  }

  private frameOf(b: Box, padX: number, padY: number, max: number): View {
    const f = this.free(), s = clamp(Math.min((f.w - 2 * padX) / Math.max(1, b.x1 - b.x0), (f.h - 2 * padY) / Math.max(1, b.y1 - b.y0)), 0.08, max);
    return { s, x: f.cx - ((b.x0 + b.x1) / 2) * s, y: f.cy - ((b.y0 + b.y1) / 2) * s };
  }

  /** After the first places are lit: a phone's strip opens on them. */
  settle(): void { if (this.resting) this.overview(0); }

  overview(ms = 900): void {
    if (!this.world) return;
    this.resting = true;
    const f = this.free(), { box, xy } = this.world;
    let to = this.frameOf(box, Math.min(40, f.w * 0.06), Math.min(20, f.h * 0.05), 3);
    if (f.h < 260) {  // a phone's strip: the whole map would be a stamp, so show the middle of it at a readable size, or where Oni last was
      const s = Math.max(to.s, (f.w * 1.5) / (box.x1 - box.x0)), on = [...this.lit].slice(-1);
      const mid = (k: 0 | 1, lo: number, hi: number, size: number) => { const c = on.length ? xy[2 * on[0] + k] : (lo + hi) / 2, half = size / 2 / s; return half * 2 > hi - lo ? (lo + hi) / 2 : clamp(c, lo + half, hi - half); };
      to = { s, x: f.cx - mid(0, box.x0, box.x1, f.w) * s, y: f.cy - mid(1, box.y0, box.y1, f.h) * s };
    }
    this.whole = to.s;
    this.fly(to, ms);
  }

  /** Travel to these places. Stays put when they are already comfortably in view, so reading three neighbours is one move. */
  goTo(nodes: number[], ms = 780): void {
    if (!this.world || !nodes.length) return;
    const xy = this.world.xy, f = this.free(), want = clamp(this.whole * 1.95, 0.8, 2.4), now = this.flight?.to ?? this.view;
    const seen = nodes.every((i) => { const x = now.x + xy[2 * i] * now.s, y = now.y + xy[2 * i + 1] * now.s; return x > f.x + f.w * 0.15 && x < f.x + f.w * 0.85 && y > f.y + f.h * 0.15 && y < f.y + f.h * 0.85; });
    if (seen && now.s > want * 0.75) return;
    this.resting = false;
    const b = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
    for (const i of nodes) { b.x0 = Math.min(b.x0, xy[2 * i]); b.x1 = Math.max(b.x1, xy[2 * i]); b.y0 = Math.min(b.y0, xy[2 * i + 1]); b.y1 = Math.max(b.y1, xy[2 * i + 1]); }
    // Lean towards the middle of the map, so a harbour at the edge is seen with its coast and not with empty sea.
    const to = this.frameOf(b, f.w * 0.24, f.h * 0.24, want), { box } = this.world, lean = (d: number, size: number) => clamp(d * to.s * 0.4, -size * 0.27, size * 0.27);
    this.fly({ s: to.s, x: to.x - lean((box.x0 + box.x1 - b.x0 - b.x1) / 2, f.w), y: to.y - lean((box.y0 + box.y1 - b.y0 - b.y1) / 2, f.h) }, ms);
  }

  private fly(to: View, ms: number): void {
    if (ms <= 0 || this.calm) { this.view = to; this.flight = null; this.request(); return; }
    const f = this.free(), centre = (v: View) => [(f.cx - v.x) / v.s, (f.cy - v.y) / v.s], [ax, ay] = centre(this.view), [bx, by] = centre(to);
    const far = (Math.hypot(ax - bx, ay - by) * Math.min(to.s, this.view.s)) / Math.max(f.w, f.h);
    this.gaps = []; this.last = 0;
    this.flight = { from: { ...this.view }, to, t0: performance.now(), ms: ms * (1 + Math.min(0.4, far * 0.4)), lift: Math.min(0.45, far * 0.35) };
    this.request();
  }

  zoom(by: number): void { this.zoomAt(this.free().cx, this.free().cy, by); this.resting = false; this.onHand?.(); }
  private zoomAt(px: number, py: number, by: number): void {
    const s = clamp(this.view.s * by, this.whole * 0.6, 8), wx = (px - this.view.x) / this.view.s, wy = (py - this.view.y) / this.view.s;
    this.view = { s, x: px - wx * s, y: py - wy * s }; this.flight = null; this.request();
  }

  // ---- frames -------------------------------------------------------------------------------------------------------

  private request(): void { if (!this.raf && !this.gone && this.app) this.raf = requestAnimationFrame(this.frame); }

  private frame = (now: number): void => {
    this.raf = 0;
    if (this.gone || !this.world) return;
    if (this.last && this.gaps.length < 600) this.gaps.push(now - this.last);
    this.last = now;
    if (this.flight) {
      const { from, to, t0, ms, lift } = this.flight, p = clamp((now - t0) / ms, 0, 1), e = ease(p), f = this.free();
      const mix = (a: number, b: number) => a + (b - a) * e;
      const s = Math.exp(mix(Math.log(from.s), Math.log(to.s)) - lift * Math.sin(Math.PI * e));
      const cx = mix((f.cx - from.x) / from.s, (f.cx - to.x) / to.s), cy = mix((f.cy - from.y) / from.s, (f.cy - to.y) / to.s);
      this.view = p >= 1 ? to : { s, x: f.cx - cx * s, y: f.cy - cy * s };
      if (p >= 1) this.flight = null;
    }
    if (this.stale) this.rebuild();
    this.root.position.set(this.view.x, this.view.y); this.root.scale.set(this.view.s);
    this.placeNames();
    Ticker.system.update(now);
    this.app.renderer.render(this.app.stage);
    this.frames++;
    this.onView?.();
    if (this.flight || this.hand) this.request(); else this.last = 0;
  };

  // ---- the hand on the map ---------------------------------------------------------------------------------------------

  private nodeAt(px: number, py: number): number {
    const w = this.world; if (!w) return -1;
    let best = -1, near = 11;
    for (let i = 0; i < w.nodes.length; i++) { const [x, y] = this.project(i), d = Math.hypot(x - px, y - py); if (d < near) { near = d; best = i; } }
    return best;
  }

  private bind(): void {
    const c = this.app.canvas, on = (ev: string, fn: (e: any) => void, o?: AddEventListenerOptions) => { c.addEventListener(ev, fn, o); this.cleanup.push(() => c.removeEventListener(ev, fn, o)); };
    const local = (e: PointerEvent | WheelEvent) => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top] as const; };
    const down = new Map<number, readonly [number, number]>();
    let moved = 0;
    const setHover = (i: number) => {
      if (i === this.hover) return;
      this.hover = i; c.style.cursor = i >= 0 ? "pointer" : "grab";
      if (i >= 0) this.hoverName.textContent = this.world!.nodes[i].label;
      this.hoverName.classList.toggle("is-on", i >= 0); this.request();
    };
    on("pointerdown", (e: PointerEvent) => { down.set(e.pointerId, local(e)); moved = 0; try { c.setPointerCapture(e.pointerId); } catch { /* synthetic pointer */ } });
    on("pointermove", (e: PointerEvent) => {
      const to = local(e), from = down.get(e.pointerId);
      if (!from) { if (e.pointerType === "mouse") setHover(this.nodeAt(...to)); return; }
      const dx = to[0] - from[0], dy = to[1] - from[1];
      moved += Math.hypot(dx, dy);
      if (moved < 4) return;
      if (!this.hand) { this.hand = true; this.resting = false; this.flight = null; c.style.cursor = "grabbing"; setHover(-1); this.onHand?.(); }
      if (down.size === 2) {
        const other = [...down].find(([id]) => id !== e.pointerId)![1], was = Math.hypot(from[0] - other[0], from[1] - other[1]), is = Math.hypot(to[0] - other[0], to[1] - other[1]);
        this.zoomAt((to[0] + other[0]) / 2, (to[1] + other[1]) / 2, is / Math.max(1, was));
      } else { this.view = { ...this.view, x: this.view.x + dx, y: this.view.y + dy }; }
      down.set(e.pointerId, to); this.request();
    });
    const up = (e: PointerEvent) => {
      if (!down.delete(e.pointerId) || down.size) return;
      if (moved < 4) { const i = this.nodeAt(...local(e)); if (i >= 0) this.onNote?.(i); }
      this.hand = false; c.style.cursor = "grab";
    };
    on("pointerup", up); on("pointercancel", up); on("pointerleave", () => { if (!down.size) setHover(-1); });
    on("wheel", (e: WheelEvent) => { e.preventDefault(); this.resting = false; setHover(-1); this.zoomAt(...local(e), Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0016))); this.onHand?.(); }, { passive: false });
  }

  destroy(): void {
    this.gone = true;
    if (this.raf) cancelAnimationFrame(this.raf);
    this.ro?.disconnect(); this.cleanup.forEach((f) => f());
    this.names.forEach((n) => n.el?.remove()); this.hoverName.remove();
    if (this.app) this.app.destroy(true, { children: true, texture: true });
  }
}
