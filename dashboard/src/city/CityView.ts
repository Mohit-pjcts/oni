// Draws the city and moves through it. Knows nothing of React, the chat or the backend: it is given a model and told where Oni is.
// It draws a frame only while something moves, and none at all once the city has fallen asleep.
import { BufferAttribute, BufferGeometry, Color, DirectionalLight, DynamicDrawUsage, HemisphereLight, InstancedBufferAttribute, InstancedMesh, LineBasicMaterial, LineSegments, Matrix4, NoToneMapping, PCFShadowMap, PerspectiveCamera, Quaternion, Scene, Vector3, WebGLRenderer } from "three";
import { settle, type Box, type Line, type Spot, type Tag } from "./labels";
import { material, shared, type Look } from "./look";
import type { CityModel } from "./model";
import type { Family } from "./plan";
import { scenery, type Scenery } from "./scenery";
import { FAMILIES, Solid, TOWERS } from "./shapes";
import { Trail } from "./trail";

const FOV = 26, ASLEEP = 20, UP = new Vector3(0, 1, 0), RAD = Math.PI / 180;
export interface Insets { top: number; right: number; bottom: number; left: number }
interface House { x: number; z: number; w: number; d: number; h: number; turn: number; r: number; mark?: number }
interface Skin { state: InstancedBufferAttribute; i: number }
type NameKind = "space" | "tool" | "note" | "live";
interface Name { key: string; kind: NameKind; text: string; at: [number, number, number]; el: HTMLElement; w: number; h: number; rank: number; on: boolean; first?: number }

const ease = (a: number, b: number, t: number) => { const k = Math.max(0, Math.min(1, (t - a) / (b - a))); return k * k * (3 - 2 * k); };

export class CityView {
  onView: () => void = () => {}; onHand: () => void = () => {}; onNote: (note: number) => void = () => {}; onSpace: (space: string) => void = () => {};
  /** Every frame drawn while the camera flies: how long since the one before, in ms. For the preview's meter. */
  onFrame: ((ms: number, flying: boolean) => void) | null = null;
  /** The line to the chat, in window pixels: names keep off it. */
  lines: Line[] = []; taken: Box[] = [];

  private scene = new Scene(); private camera = new PerspectiveCamera(FOV, 1, 20, 4000);
  private sky = new HemisphereLight(); private sun = new DirectionalLight();
  private trail = new Trail(); private scenes: Scenery | null = null; private links: LineSegments;
  private model: CityModel | null = null; private look: Look;
  private houses: House[] = []; private skins: Skin[] = []; private now_: Float32Array = new Float32Array(0); private want: Float32Array = new Float32Array(0); private stirring = false;
  private names = new Map<string, Name>(); private spots = new Map<string, Spot>(); private settledAt = 0;
  private w = 1; private h = 1; private inset: Insets = { top: 0, right: 0, bottom: 0, left: 0 };
  // The camera as three springs: what it looks at, and how far it is from it (as a logarithm, so zooming feels even).
  private at = { x: 0, z: 0, l: Math.log(800) }; private to = { x: 0, z: 0, l: Math.log(800) }; private v = { x: 0, z: 0, l: 0 }; private far = 800; private whole = true;
  private frame = 0; private last = 0; private clock = 0; private awake = 0; private moving = false; private keep = false; private hidden = false;
  private live: { place: number; tool: boolean } | null = null; private hover = -1;
  private off: (() => void)[] = []; private reduced = matchMedia("(prefers-reduced-motion: reduce)");

  static create(host: HTMLElement, tags: HTMLElement, look: Look): CityView { return new CityView(host, tags, look, new WebGLRenderer({ antialias: true, powerPreference: "high-performance" })); }

  private constructor(private host: HTMLElement, private tags: HTMLElement, look: Look, private gl: WebGLRenderer) {
    this.look = look;
    gl.setPixelRatio(Math.min(1.5, devicePixelRatio)); gl.toneMapping = NoToneMapping; gl.shadowMap.enabled = true; gl.shadowMap.type = PCFShadowMap; gl.shadowMap.autoUpdate = false;
    gl.domElement.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none;outline:0"; host.appendChild(gl.domElement);
    this.sun.position.set(-260, 330, 190); this.sun.castShadow = true; this.sun.shadow.mapSize.set(4096, 4096); this.sun.shadow.radius = 2.5; this.sun.shadow.bias = -0.0006; this.sun.shadow.normalBias = 0.35;
    this.links = new LineSegments(new BufferGeometry(), new LineBasicMaterial({ transparent: true, opacity: 0.6, depthTest: false })); this.links.frustumCulled = false; this.links.renderOrder = 8; this.links.visible = false;
    this.scene.add(this.sky, this.sun, this.sun.target, this.trail.mesh, this.links);
    this.setLook(look); this.hands();
    const ro = new ResizeObserver(() => this.resize()); ro.observe(host); this.off.push(() => ro.disconnect());
    const seen = () => { this.hidden = document.hidden; if (!this.hidden) this.wake(1); }; document.addEventListener("visibilitychange", seen); this.off.push(() => document.removeEventListener("visibilitychange", seen));
    this.resize();
  }

  // ---- what is there ---------------------------------------------------------------------------------------------------
  setCity(model: CityModel) {
    this.model = model;
    for (const o of [...this.scene.children]) if (o.userData.city) { this.scene.remove(o); }
    const { plan } = model, n = model.notes;
    this.houses = new Array(n + TOWERS.length); this.skins = new Array(n + TOWERS.length);
    this.now_ = new Float32Array((n + TOWERS.length) * 4); this.want = new Float32Array((n + TOWERS.length) * 4);
    for (let i = 0; i < n + TOWERS.length; i++) this.now_[i * 4] = this.want[i * 4] = 1;
    const pose = new Matrix4(), turn = new Quaternion(), tone = new Color(), solid = material("house", { vertexColors: true }), ghost = material("ghost", { vertexColors: true });
    const raise = (geometry: BufferGeometry, own: { place: number; house: House; fill: number; seed: number; light: number; unit: boolean }[]) => {
      const dim = new Float32Array(own.length * 3), lookAt = new Float32Array(own.length * 2), state = new InstancedBufferAttribute(new Float32Array(own.length * 4), 4); state.setUsage(DynamicDrawUsage);
      const a = new InstancedMesh(geometry, solid, own.length);
      own.forEach(({ place, house: o, fill, seed, light, unit }, i) => {
        a.setMatrixAt(i, pose.compose(new Vector3(o.x, 0.15, o.z), turn.setFromAxisAngle(UP, o.turn), unit ? new Vector3(o.w, o.h, o.d) : new Vector3(1, 1, 1)));
        dim.set(unit ? [o.w, o.h, o.d] : [1, 1, 1], i * 3); lookAt.set([fill, seed], i * 2); state.setX(i, 1);
        a.setColorAt(i, tone.setScalar(light)); this.houses[place] = o; this.skins[place] = { state, i };
      });
      geometry.setAttribute("aDim", new InstancedBufferAttribute(dim, 3)); geometry.setAttribute("aLook", new InstancedBufferAttribute(lookAt, 2)); geometry.setAttribute("aState", state);
      // The same houses once more, seen through: only those that stand in front of Oni are drawn by it.
      const b = new InstancedMesh(geometry, ghost, own.length); b.instanceMatrix = a.instanceMatrix; b.instanceColor = a.instanceColor;
      a.castShadow = a.receiveShadow = true; b.renderOrder = 5; b.visible = false;
      for (const m of [a, b]) { m.frustumCulled = false; m.userData.city = true; this.scene.add(m); }
      a.userData.ghost = b;
    };
    this.paint = () => { solid.color.set(this.look.house); ghost.color.set(this.look.house); };
    for (const family of Object.keys(FAMILIES) as Family[]) {
      const own = plan.buildings.filter((b) => b.family === family);
      if (own.length) raise(FAMILIES[family](), own.map((b) => ({ place: b.note, house: { x: b.x, z: b.z, w: b.w, d: b.d, h: b.h, turn: b.turn, r: Math.hypot(b.w, b.d) / 2 }, fill: b.fill, seed: b.seed, light: 0.9 + 0.1 * b.seed, unit: true })));
    }
    TOWERS.forEach((t, i) => raise(t.build(new Solid()).done(), [{ place: n + i, house: { x: t.x, z: t.z, w: t.r * 2, d: t.r * 2, h: t.top, turn: 0, r: t.r, mark: t.mark }, fill: 0.93, seed: 0.13 + i * 0.07, light: 1.08, unit: false }]));
    this.scenes = scenery(plan); this.scenes.group.userData.city = true; this.scene.add(this.scenes.group);
    shared.uHalf.value = Math.max(...plan.half);
    const reach = Math.max(...plan.half) * 1.5, s = this.sun.shadow.camera; s.left = s.bottom = -reach; s.right = s.top = reach; s.near = 20; s.far = 900; s.updateProjectionMatrix();

    this.names.forEach((o) => o.el.remove()); this.names.clear(); this.spots.clear();
    plan.districts.forEach((d, i) => { if (d.notes.length > 2) this.name(`s:${d.id}`, "space", d.label, [d.x, d.top * 0.4, d.z], 200 - i, d.space ? () => this.onSpace(d.space!) : undefined, d.space ? `Show only ${d.label}` : undefined); });
    TOWERS.forEach((t, i) => { this.name(`t:${t.key}`, "tool", t.label, [t.x, t.top, t.z], 300 - i).first = t.first; });
    this.setLook(this.look); this.fit(); this.settleNow();
  }
  private paint: () => void = () => {};

  setLook(l: Look) {
    this.look = l;
    this.sky.color.set(l.sky); this.sky.groundColor.set(l.bounce); this.sky.intensity = l.sky_; this.sun.color.set(l.sun); this.sun.intensity = l.sun_;
    for (const [k, c] of [["uBack", l.back], ["uOni", l.oni], ["uWindow", l.window], ["uLit", l.lit], ["uPoint", l.point]] as const) (shared[k].value as Color).set(c);
    shared.uNight.value = l.dark ? 1 : 0;
    this.gl.setClearColor(l.back); this.trail.colour(l.oni); (this.links.material as LineBasicMaterial).color.set(l.link);
    this.paint(); this.scenes?.colour(l); this.gl.shadowMap.needsUpdate = true; this.wake(0.3);
  }
  /** What lies over the city's edges: it is framed in the room that is left. */
  setInsets(i: Insets) { this.inset = i; this.resize(); if (this.whole) { this.fit(); this.settleNow(); } }
  private get mid() { const i = this.inset; return { x: (i.left + this.w - i.right) / 2, y: (i.top + this.h - i.bottom) / 2, w: Math.max(80, this.w - i.left - i.right), h: Math.max(80, this.h - i.top - i.bottom) }; }
  private resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight; if (!w || !h) return;
    if (w !== this.w || h !== this.h) { this.w = w; this.h = h; this.gl.setSize(w, h, false); this.camera.aspect = w / h; this.trail.size(w, h); }
    const m = this.mid; this.camera.setViewOffset(w, h, w / 2 - m.x, h / 2 - m.y, w, h); this.trail.edge(this.inset.right > 40 ? w - this.inset.right + 20 : w, this.gl.getPixelRatio()); this.settledAt = 0; this.wake(0.2);
  }

  // ---- the camera ------------------------------------------------------------------------------------------------------
  /** Lower when close, so that you see fronts; higher from afar, so that the city reads as a plan with its hills behind. */
  private tilt(dist: number) { return (32.5 + 5 * ease(Math.log(130), Math.log(this.far), Math.log(dist))) * RAD; }
  private see(x: number, y: number, z: number, c = this.at): [number, number, number] {
    const d = Math.exp(c.l), p = this.tilt(d), rx = x - c.x, rz = z - c.z, depth = d - y * Math.sin(p) - rz * Math.cos(p), f = this.h / 2 / Math.tan((FOV / 2) * RAD), m = this.mid;
    return [m.x + (f * rx) / depth, m.y - (f * (y * Math.cos(p) - rz * Math.sin(p))) / depth, depth];
  }
  /** Where a place's roof is in the window. */
  project(place: number): [number, number] { const o = this.houses[place]; if (!o) return [-99, -99]; const [x, y] = this.see(o.x + (o.mark ?? 0), o.h + 1, o.z); return [x, y]; }
  /** The nearest view that holds all of these points, with `air` pixels around them. */
  private frameOf(points: [number, number, number][], air: number, nearest: number): { x: number; z: number; l: number } {
    const m = this.mid, c = { x: points.reduce((s, p) => s + p[0], 0) / points.length, z: points.reduce((s, p) => s + p[2], 0) / points.length, l: 0 };
    let lo = Math.log(nearest), hi = Math.log(2600);
    for (let k = 0; k < 18; k++) {
      c.l = (lo + hi) / 2;
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (const p of points) { const [x, y] = this.see(...p, c); x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
      const u = Math.exp(c.l) * 2 * Math.tan((FOV / 2) * RAD) / this.h;
      c.x += ((x0 + x1) / 2 - m.x) * u; c.z += (((y0 + y1) / 2 - m.y) * u) / Math.sin(this.tilt(Math.exp(c.l)));
      if (x1 - x0 > m.w - 2 * air || y1 - y0 > m.h - 2 * air) lo = c.l; else hi = c.l;
    }
    c.l = hi; return c;
  }
  private fit() {
    if (!this.model) return;
    const { outline } = this.model.plan, pts = outline.map(([x, z]): [number, number, number] => [x, z < 0 ? 14 : 0, z]), f = this.frameOf(pts, 26, 200);
    f.l += Math.log(1.1);  // a little further back, so that the harbour, the bridge and the hills are in it
    this.far = Math.exp(f.l); Object.assign(this.to, f); this.whole = true;
  }
  overview() { this.fit(); this.fly(); }
  /** Close enough to read a building's front but never more than half the window's height, so that you still see where it stands: with its foot, its roof and the name on it in the window. */
  close(place: number) { const o = this.houses[place]; if (!o) return; this.whole = false; Object.assign(this.to, this.frameOf([[o.x, 0, o.z], [o.x, o.h, o.z]], Math.max(120, this.mid.h * 0.24), 170)); this.fly(); }
  /** All of these places at once, never closer than a district. */
  hold(places: number[]) {
    const p = places.map((i) => this.houses[i]).filter(Boolean); if (!p.length) return;
    this.whole = false; Object.assign(this.to, this.frameOf(p.flatMap((o): [number, number, number][] => [[o.x, 0, o.z], [o.x, o.h, o.z]]), 90, 330)); this.to.l = Math.min(this.to.l, Math.log(this.far)); this.fly();
  }
  district(space: string) { const d = this.model?.plan.districts.find((x) => x.space === space); if (!d) return this.overview(); this.whole = false; Object.assign(this.to, this.frameOf(d.ground.map(([x, z]): [number, number, number] => [x, 4, z]), 40, 240)); this.fly(); }
  /** Whether a place can be seen from here, not only counted as being there. */
  inSight(place: number) { const o = this.houses[place]; if (!o) return false; const [x, y] = this.see(o.x, o.h, o.z, this.to), m = this.mid; return Math.abs(x - m.x) < m.w / 2 - 40 && Math.abs(y - m.y) < m.h / 2 - 40; }
  zoom(by: number, px?: number, py?: number) {
    const m = this.mid, was = Math.exp(this.to.l), l = Math.max(Math.log(110), Math.min(Math.log(this.far * 1.5), this.to.l - Math.log(by))), u = ((was - Math.exp(l)) * 2 * Math.tan((FOV / 2) * RAD)) / this.h;
    if (px !== undefined && py !== undefined) { this.to.x += (px - m.x) * u; this.to.z += ((py - m.y) * u) / Math.sin(this.tilt(was)); }
    this.to.l = l; this.whole = false; this.leash(); this.fly();
  }
  private leash() { const h = this.model?.plan.half; if (h) { this.to.x = Math.max(-h[0] * 1.3, Math.min(h[0] * 1.3, this.to.x)); this.to.z = Math.max(-h[1] * 1.3, Math.min(h[1] * 1.3, this.to.z)); } }
  private fly() { if (this.reduced.matches) this.settleNow(); this.moving = true; this.behind(); this.wake(ASLEEP); }
  private settleNow() { Object.assign(this.at, this.to); this.v = { x: 0, z: 0, l: 0 }; this.settledAt = 0; this.wake(0.3); }

  // ---- Oni ---------------------------------------------------------------------------------------------------------------
  /** Where Oni is and has been in the message that is shown. `fresh`: this is happening now, so the last hop is drawn as it is made. */
  setOni(route: number[], live: { place: number; tool: boolean; text: string } | null, fresh: boolean) {
    this.live = live;
    this.trail.follow(route.map((p) => this.houses[p]).filter(Boolean).map((o) => new Vector3(o.x + (o.mark ?? 0), o.h + 1, o.z)), this.clock, fresh);
    if (live) { const o = this.houses[live.place]; this.name("live", "live", live.text, [o.x + (o.mark ?? 0), o.h, o.z], 1000); } else this.drop("live");
    this.settledAt = 0; this.states(); this.wake(ASLEEP);
  }
  /** Buildings between the camera and Oni go nearly clear, judged from where the camera is going. */
  private behind() { this.states(); }
  private states() {
    const n = this.houses.length; if (!n) return;
    const d = Math.exp(this.to.l), p = this.tilt(d), cx = this.to.x, cz = this.to.z + d * Math.cos(p), cy = d * Math.sin(p), t = this.live ? this.houses[this.live.place] : null;
    let hx = 0, hz = 0, slope = 0;
    if (t) { const l = Math.hypot(cx - t.x, cz - t.z); hx = (cx - t.x) / l; hz = (cz - t.z) / l; slope = (cy - t.h * 0.2) / l; }
    for (let i = 0; i < n; i++) {
      const o = this.houses[i], k = i * 4; let clear = 1;
      if (t && o !== t) { const rx = o.x - t.x, rz = o.z - t.z, along = rx * hx + rz * hz, side = Math.abs(rx * hz - rz * hx); if (along > 1 && side < (o.r + t.r) * 0.86 && o.h > t.h * 0.2 + (along - t.r) * slope) clear = 0.13; }
      this.want[k] = clear; this.want[k + 1] = this.live?.place === i ? 1 : 0; this.want[k + 2] = i === this.hover && this.live?.place !== i ? 1 : 0; this.want[k + 3] = this.live?.place === i && this.live.tool ? 1 : 0;
    }
    this.stirring = true;
  }
  private stir(dt: number) {
    let left = false; const fast = 1 - Math.exp(-dt * 26), slow = 1 - Math.exp(-dt * 9), touched = new Set<InstancedBufferAttribute>();
    for (let i = 0; i < this.houses.length; i++) for (let c = 0; c < 4; c++) {
      const k = i * 4 + c, d = this.want[k] - this.now_[k]; if (!d) continue;
      this.now_[k] = Math.abs(d) < 0.006 ? this.want[k] : this.now_[k] + d * (c ? fast : slow); if (this.now_[k] !== this.want[k]) left = true;
      const { state, i: at } = this.skins[i]; state.array[at * 4 + c] = this.now_[k]; touched.add(state);
    }
    for (const s of touched) s.needsUpdate = true;
    if (touched.size) for (const o of this.scene.children) if (o.userData.ghost) { const s = (o as InstancedMesh).geometry.getAttribute("aState"); let any = false; for (let i = 0; i < s.count && !any; i++) any = s.getX(i) < 0.995; o.userData.ghost.visible = any; }
    this.stirring = left;
  }

  // ---- names -------------------------------------------------------------------------------------------------------------
  private name(key: string, kind: NameKind, text: string, at: [number, number, number], rank: number, press?: () => void, hint?: string) {
    let o = this.names.get(key);
    if (!o) {
      const el = document.createElement(press ? "button" : "span"); el.className = `city-name city-name-${kind}`; if (press) { el.addEventListener("click", press); (el as HTMLButtonElement).type = "button"; }
      if (hint) el.title = hint;
      this.tags.appendChild(el); o = { key, kind, text: "", at, el, w: 0, h: 0, rank, on: false }; this.names.set(key, o);
    }
    o.at = at; o.rank = rank;
    if (o.text !== text) { o.text = text; o.el.textContent = text; o.w = o.el.offsetWidth; o.h = o.el.offsetHeight; }
    return o;
  }
  private drop(key: string) { const o = this.names.get(key); if (o) { o.el.remove(); this.names.delete(key); this.spots.delete(key); } }
  /** The text size changed: the names have to be measured again. */
  remeasure() { for (const o of this.names.values()) { o.w = o.el.offsetWidth; o.h = o.el.offsetHeight; } this.settledAt = 0; this.wake(0.2); }
  private letter() {
    const m = this.model; if (!m) return;
    const unit = this.h / 2 / Math.tan((FOV / 2) * RAD) / Math.exp(this.at.l);  // pixels to a metre in the middle of the view
    if (this.clock - this.settledAt > 0.1 || !this.settledAt) {
      this.settledAt = this.clock || 1e-6;
      // What the towers and Oni's building cover in the window: no other name lies on them, and what stands behind them has none.
      const front = [...this.houses.slice(m.notes), ...(this.live && this.live.place < m.notes ? [this.houses[this.live.place]] : [])].map((o) => { const [x, y, depth] = this.see(o.x, o.h, o.z), foot = this.see(o.x, 0, o.z)[1], r = (o.r * (this.h / 2 / Math.tan((FOV / 2) * RAD))) / depth; return { x: x - r, y, w: 2 * r, h: foot - y, depth }; });
      const behind = (x: number, y: number, depth: number) => front.some((b) => depth > b.depth && x > b.x && x < b.x + b.w && y > b.y && y < b.y + b.h);
      // Close by, the best linked notes in view get their names; and the one that is pointed at always.
      const wanted = new Set<string>();
      if (unit > 4.4 && !this.moving) {
        const mid = this.mid, seen: [number, number][] = [];
        for (let i = 0; i < m.notes; i++) { const o = this.houses[i], [x, y, depth] = this.see(o.x, o.h, o.z); if (!behind(x, y, depth) && Math.abs(x - mid.x) < mid.w / 2 && Math.abs(y - mid.y) < mid.h / 2 && this.want[i * 4] > 0.9) seen.push([i, o.h]); }
        for (const [i] of seen.sort((a, b) => b[1] - a[1]).slice(0, 16)) wanted.add(`n:${i}`);
      }
      if (this.hover >= 0 && this.hover < m.notes) wanted.add(`n:${this.hover}`);
      if (this.live) wanted.delete(`n:${this.live.place}`);
      for (const k of [...this.names.keys()]) if (k.startsWith("n:") && !wanted.has(k)) this.drop(k);
      for (const k of wanted) { const i = Number(k.slice(2)), o = this.houses[i]; this.name(k, "note", m.names[i], [o.x, o.h, o.z], i === this.hover ? 900 : 100 + o.h, () => this.onNote(i), "Open in Obsidian"); }
      const tower = this.live && this.live.place >= m.notes ? `t:${TOWERS[this.live.place - m.notes].key}` : "", mid = this.mid, tags: Tag[] = [];
      for (const o of [...this.names.values()].sort((a, b) => b.rank - a.rank)) {
        if (o.key === tower || (o.kind === "space" && unit > 9)) continue;
        const [x, y] = this.see(...o.at), foot = o.kind === "space" || o.kind === "live" ? 0 : this.see(o.at[0], 0, o.at[2] + 5)[1] - y; tags.push({ key: o.key, x, y, w: o.w, h: o.h, over: o.kind === "space", gap: o.kind === "live" ? 18 : 7, foot, first: o.first, avoid: o.kind === "space" || o.kind === "note" ? front : undefined });
      }
      this.spots = settle(tags, this.taken, this.lines, { x: mid.x - mid.w / 2 - 4, y: mid.y - mid.h / 2 - 4, w: mid.w + 8, h: mid.h + 8 }, this.spots);
      for (const o of this.names.values()) { const on = this.spots.has(o.key); if (on !== o.on) { o.on = on; o.el.classList.toggle("is-on", on); } }
    }
    for (const o of this.names.values()) { const s = this.spots.get(o.key); if (!s) continue; const [x, y] = this.see(...o.at); o.el.style.transform = `translate(${(x + s.dx).toFixed(1)}px, ${(y + s.dy).toFixed(1)}px)`; }
  }
  /** Names move out of the way of a line or marker that has just appeared. */
  makeRoom() { this.settledAt = 0; this.wake(0.05); }

  // ---- the hand ----------------------------------------------------------------------------------------------------------
  private pick(px: number, py: number): number {
    let best = -1, near = Infinity;
    // Every building as the box it takes in the window: exact enough for a pointer, and 600 of them take a tenth of a millisecond.
    for (let i = 0; i < this.houses.length; i++) {
      if (this.now_[i * 4] < 0.9) continue;
      const o = this.houses[i], [x0, y0, depth] = this.see(o.x, 0, o.z), [, y1] = this.see(o.x, o.h, o.z), half = (o.r * 0.82 * (this.h / 2 / Math.tan((FOV / 2) * RAD))) / depth;
      if (Math.abs(px - x0) < half && py < y0 + half * 0.4 && py > y1 - half * 0.45 && depth < near) { near = depth; best = i; }
    }
    return best;
  }
  private point(i: number) {
    if (i === this.hover) return;
    this.hover = i; this.gl.domElement.style.cursor = i >= 0 && this.model && i < this.model.notes ? "pointer" : ""; this.states(); this.settledAt = 0;
    const near = i >= 0 && this.model ? this.model.near[i] ?? [] : [], from = this.houses[i], p: number[] = [];
    // The links of one note, as low arches from roof to roof.
    for (const j of near) { const to = this.houses[j], lift = 4 + Math.hypot(to.x - from.x, to.z - from.z) * 0.12; let last = [from.x, from.h, from.z]; for (let k = 1; k <= 10; k++) { const t = k / 10, now = [from.x + (to.x - from.x) * t, from.h + (to.h - from.h) * t + 4 * lift * t * (1 - t), from.z + (to.z - from.z) * t]; p.push(...last, ...now); last = now; } }
    this.links.visible = p.length > 0; this.links.geometry.dispose(); this.links.geometry = new BufferGeometry(); this.links.geometry.setAttribute("position", new BufferAttribute(new Float32Array(p), 3));
    this.wake(0.5);
  }
  private hands() {
    const el = this.gl.domElement; let down: { x: number; y: number; moved: boolean } | null = null;
    const on = <K extends keyof HTMLElementEventMap>(type: K, fn: (e: HTMLElementEventMap[K]) => void, o?: AddEventListenerOptions) => { el.addEventListener(type, fn, o); this.off.push(() => el.removeEventListener(type, fn, o)); };
    on("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY, moved: false }; el.setPointerCapture(e.pointerId); });
    on("pointermove", (e) => {
      const r = el.getBoundingClientRect();
      if (!down) { if (e.pointerType !== "touch") this.point(this.pick(e.clientX - r.left, e.clientY - r.top)); return; }
      const dx = e.clientX - down.x, dy = e.clientY - down.y; if (!down.moved && Math.hypot(dx, dy) < 4) return;
      if (!down.moved) { down.moved = true; this.point(-1); this.onHand(); }
      down.x = e.clientX; down.y = e.clientY;
      const d = Math.exp(this.at.l), u = (d * 2 * Math.tan((FOV / 2) * RAD)) / this.h; this.to.x = this.at.x - dx * u; this.to.z = this.at.z - (dy * u) / Math.sin(this.tilt(d)); this.leash();
      Object.assign(this.at, { x: this.to.x, z: this.to.z }); this.v.x = this.v.z = 0; this.whole = false; this.moving = true; this.wake(ASLEEP);
    });
    const up = (e: PointerEvent) => { const was = down; down = null; if (was && !was.moved && e.type === "pointerup") { const r = el.getBoundingClientRect(), i = this.pick(e.clientX - r.left, e.clientY - r.top); if (i >= 0 && this.model && i < this.model.notes) this.onNote(i); } };
    on("pointerup", up); on("pointercancel", up); on("pointerleave", () => { if (!down) this.point(-1); });
    on("wheel", (e) => { e.preventDefault(); const r = el.getBoundingClientRect(); this.onHand(); this.zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY * (e.deltaMode ? 16 : 1))) * (e.ctrlKey ? 0.012 : 0.0035)), e.clientX - r.left, e.clientY - r.top); }, { passive: false });
  }

  // ---- time ----------------------------------------------------------------------------------------------------------------
  /** Boats and water go on moving even when nothing happens. */
  keepMoving(on: boolean) { this.keep = on; this.wake(on ? 1 : ASLEEP); }
  get asleep() { return !this.frame; }
  private wake(seconds: number) { this.awake = Math.max(this.awake, this.clock + seconds); if (!this.frame && !this.hidden) { this.last = 0; this.frame = requestAnimationFrame(this.tick); } }
  private tick = (t: number) => {
    const gap = this.last ? t - this.last : 16.7; this.last = t;
    const dt = Math.min(0.05, gap / 1000); this.clock += dt; shared.uTime.value = this.clock;
    const flying = this.moving;
    if (this.moving) {
      // A spring that never overshoots: it can be sent somewhere else half way without a jolt.
      const w = 5.2, k = Math.exp(-w * dt); let rest = true;
      for (const c of ["x", "z", "l"] as const) { const d = this.at[c] - this.to[c], q = (this.v[c] + w * d) * dt; this.v[c] = (this.v[c] - w * q) * k; this.at[c] = this.to[c] + (d + q) * k; if (Math.abs(this.at[c] - this.to[c]) > (c === "l" ? 0.0006 : 0.05)) rest = false; }
      if (rest) { this.moving = false; Object.assign(this.at, this.to); this.settledAt = 0; }
    }
    if (this.stirring) this.stir(dt);
    if (!this.reduced.matches) this.scenes?.move(this.clock);
    const d = Math.exp(this.at.l), p = this.tilt(d); this.camera.position.set(this.at.x, d * Math.sin(p), this.at.z + d * Math.cos(p)); this.camera.lookAt(this.at.x, 0, this.at.z);
    this.gl.render(this.scene, this.camera); this.letter(); this.onView(); this.onFrame?.(gap, flying);
    const idle = !this.moving && !this.stirring && this.clock > this.awake && this.clock > this.trail.busyUntil + 0.5;
    this.frame = this.hidden || (idle && !(this.keep && !this.reduced.matches)) ? 0 : requestAnimationFrame(this.tick);
  };
  destroy() { cancelAnimationFrame(this.frame); this.frame = 0; this.hidden = true; this.off.forEach((f) => f()); this.names.forEach((o) => o.el.remove()); this.gl.dispose(); this.gl.forceContextLoss(); this.gl.domElement.remove(); }
}
