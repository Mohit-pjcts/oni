// The same city as a plan from straight above, for phones and for computers whose graphics cannot keep up. A plain 2D drawing: it
// needs none of the 3D code, and a frame is drawn only when something has changed.
import type { Look } from "./colours";
import { settle, type Box, type Line, type Tag } from "./labels";
import type { CityModel } from "./model";
import type { Pt } from "./plan";
import { TOWERS } from "./towers";
import { Glide, Names, type Insets, type View } from "./view";

interface Lot { x: number; z: number; w: number; d: number; h: number; turn: number; r: number }

export class FlatView implements View {
  onView: () => void = () => {}; onHand: () => void = () => {}; onNote: (note: number) => void = () => {}; onSpace: (space: string) => void = () => {}; onSlow: () => void = () => {};
  lines: Line[] = []; taken: Box[] = [];
  private canvas = document.createElement("canvas"); private g: CanvasRenderingContext2D; private names: Names;
  private model: CityModel | null = null; private lots: Lot[] = []; private route: number[] = []; private live: { place: number; tool: boolean } | null = null;
  // l is the logarithm of pixels to a metre.
  private glide = new Glide(0); private far = 1; private whole = true; private w = 1; private h = 1; private inset: Insets = { top: 0, right: 0, bottom: 0, left: 0 };
  private frame = 0; private last = 0; private moving = false; private hover = -1; private off: (() => void)[] = []; private reduced = matchMedia("(prefers-reduced-motion: reduce)");

  constructor(private host: HTMLElement, tags: HTMLElement, private look: Look) {
    this.g = this.canvas.getContext("2d")!; this.names = new Names(tags);
    this.canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;touch-action:none"; host.appendChild(this.canvas);
    const ro = new ResizeObserver(() => this.resize()); ro.observe(host); this.off.push(() => ro.disconnect());
    this.hands(); this.resize();
  }

  setCity(model: CityModel) {
    this.model = model; const { plan } = model;
    this.lots = new Array(model.notes);
    for (const b of plan.buildings) this.lots[b.note] = { ...b, r: Math.hypot(b.w, b.d) / 2 };
    for (const t of TOWERS) this.lots.push({ x: t.x, z: t.z, w: t.r * 2, d: t.r * 1.5, h: t.top, turn: 0, r: t.r });
    this.names.clear();
    plan.districts.forEach((d, i) => { if (d.notes.length > 2) this.names.set(`s:${d.id}`, "space", d.label, [d.x, 0, d.z], 200 - i, d.space ? () => this.onSpace(d.space!) : undefined, d.space ? `Show only ${d.label}` : undefined); });
    TOWERS.forEach((t, i) => this.names.set(`t:${t.key}`, "tool", t.label, [t.x, 0, t.z - t.r * 0.75], 180 - i));
    this.fit(); this.glide.cut(); this.draw();
  }
  setLook(l: Look) { this.look = l; this.draw(); }
  setInsets(i: Insets) { this.inset = i; if (this.whole) { this.fit(); this.glide.cut(); } this.draw(); }
  keepMoving() { /* a plan has no boats */ }
  makeRoom() { this.draw(); }
  remeasure() { this.names.measure(); this.draw(); }
  setOni(route: number[], live: { place: number; tool: boolean; text: string } | null) {
    this.route = route.filter((p) => this.lots[p]); this.live = live;
    if (live) { const o = this.lots[live.place]; this.names.set("live", "live", live.text, [o.x, 0, o.z], 1000); } else this.names.drop("live");
    this.draw();
  }

  // ---- where it is looked at from ------------------------------------------------------------------------------------------
  private get mid() { const i = this.inset; return { x: (i.left + this.w - i.right) / 2, y: (i.top + this.h - i.bottom) / 2, w: Math.max(60, this.w - i.left - i.right), h: Math.max(40, this.h - i.top - i.bottom) }; }
  private see(x: number, z: number, c = this.glide.at): [number, number] { const k = Math.exp(c.l), m = this.mid; return [m.x + (x - c.x) * k, m.y + (z - c.z) * k]; }
  project(place: number): [number, number] { const o = this.lots[place]; return o ? this.see(o.x, o.z) : [-99, -99]; }
  inSight(place: number) { const [x, y] = this.lots[place] ? this.see(this.lots[place].x, this.lots[place].z, this.glide.to) : [-999, -999], m = this.mid; return Math.abs(x - m.x) < m.w / 2 - 20 && Math.abs(y - m.y) < m.h / 2 - 12; }
  private aim(p: Pt[], air: number, nearest: number) {
    const xs = p.map((q) => q[0]), zs = p.map((q) => q[1]), x0 = Math.min(...xs), x1 = Math.max(...xs), z0 = Math.min(...zs), z1 = Math.max(...zs), m = this.mid;
    Object.assign(this.glide.to, { x: (x0 + x1) / 2, z: (z0 + z1) / 2, l: Math.log(Math.min(nearest, (m.w - 2 * air) / Math.max(1, x1 - x0), Math.max(20, m.h - 2 * air) / Math.max(1, z1 - z0))) });
  }
  private fit() { if (this.model) {
    this.aim(this.model.plan.outline, 6, 8);
    // In the low strip above a phone's conversation the whole city would be a stamp: there it fills the width, with downtown in the middle.
    if (this.mid.h < this.mid.w * 0.6) Object.assign(this.glide.to, { x: 0, z: 0, l: Math.log(this.mid.w / (1.9 * this.model.plan.half[0])) });
    this.far = this.glide.to.l; this.whole = true;
  } }
  overview() { this.fit(); this.fly(); }
  close(place: number) { const o = this.lots[place]; if (!o) return; this.whole = false; Object.assign(this.glide.to, { x: o.x, z: o.z, l: Math.max(this.far, Math.log(Math.min(4, this.mid.h / 60))) }); this.fly(); }
  hold(places: number[]) { const p = places.map((i) => this.lots[i]).filter(Boolean); if (!p.length) return; this.whole = false; this.aim(p.map((o): Pt => [o.x, o.z]), 24, 2.4); this.fly(); }
  district(space: string) { const d = this.model?.plan.districts.find((x) => x.space === space); if (!d) return this.overview(); this.whole = false; this.aim(d.ground, 10, 6); this.fly(); }
  zoom(by: number, px?: number, py?: number) {
    const { to } = this.glide, m = this.mid, was = Math.exp(to.l), l = Math.max(this.far - 0.4, Math.min(Math.log(14), to.l + Math.log(by))), u = 1 / was - 1 / Math.exp(l);
    if (px !== undefined && py !== undefined) { to.x += (px - m.x) * u; to.z += (py - m.y) * u; }
    to.l = l; this.whole = false; this.fly();
  }
  private fly() { if (this.reduced.matches) this.glide.cut(); else this.moving = true; this.draw(); }

  // ---- the drawing ---------------------------------------------------------------------------------------------------------
  private draw() { if (!this.frame && this.w > 1) { this.last = 0; this.frame = requestAnimationFrame(this.tick); } }
  private tick = (t: number) => {
    this.frame = 0; const dt = this.last ? Math.min(0.05, (t - this.last) / 1000) : 0.016; this.last = t;
    if (this.moving && this.glide.step(dt)) this.moving = false;
    this.paint(); this.letter(); this.onView();
    if (this.moving && !this.frame) this.frame = requestAnimationFrame(this.tick);
  };
  private paint() {
    const { g, look: l } = this, s = Math.min(2, devicePixelRatio), k = Math.exp(this.glide.at.l) * s, [ox, oy] = this.see(0, 0), plan = this.model?.plan;
    g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = l.back; g.fillRect(0, 0, this.canvas.width, this.canvas.height); if (!plan) return;
    g.fillStyle = l.water; g.fillRect(0, 0, this.canvas.width, this.canvas.height);
    g.setTransform(k, 0, 0, k, ox * s, oy * s);
    const shape = (p: Pt[]) => { p.forEach(([x, z], i) => (i ? g.lineTo(x, z) : g.moveTo(x, z))); g.closePath(); }, all = (colour: string, shapes: Pt[][]) => { g.fillStyle = colour; g.beginPath(); shapes.forEach(shape); g.fill(); };
    all(l.street, [plan.quay]); all(l.land, [...plan.districts.map((d) => d.ground), plan.downtown]); all(l.pave, plan.districts.flatMap((d) => d.blocks));
    g.fillStyle = l.tree; g.beginPath(); for (const t of plan.trees) { g.moveTo(t.x + t.r, t.z); g.arc(t.x, t.z, t.r, 0, 7); } g.fill();
    // A house is its roof and the shadow it throws: the taller, the longer.
    const box = (o: Lot, by: number) => { const c = Math.cos(o.turn), n = Math.sin(o.turn), at = (u: number, v: number): Pt => [o.x + by + u * c + v * n, o.z + by * 0.7 - u * n + v * c]; shape([at(-o.w / 2, -o.d / 2), at(o.w / 2, -o.d / 2), at(o.w / 2, o.d / 2), at(-o.w / 2, o.d / 2)]); };
    const notes = this.model!.notes, roofs = (colour: string, lots: Lot[]) => { g.fillStyle = colour; g.beginPath(); lots.forEach((o) => box(o, 0)); g.fill(); };
    g.fillStyle = "rgb(0 0 0 / 0.16)"; g.beginPath(); for (const o of this.lots) box(o, Math.min(4, o.h * 0.11)); g.fill();
    roofs(l.house2, this.lots.slice(0, notes).filter((o) => o.h <= 8)); roofs(l.dark ? l.house : l.bridge, this.lots.slice(0, notes).filter((o) => o.h > 8)); roofs(l.dark ? l.tower : l.link, this.lots.slice(notes));
    const mark = this.live?.place ?? this.hover; if (this.lots[mark]) roofs(this.live ? l.oni : l.point, [this.lots[mark]]);
    // The way Oni came: the newest stretch strong, the one before quiet, the rest a thread.
    g.strokeStyle = l.oni; g.lineCap = "round"; const last = this.route.length - 1;
    for (let i = 1; i <= last; i++) { const a = this.lots[this.route[i - 1]], b = this.lots[this.route[i]], dx = b.x - a.x, dz = b.z - a.z; g.globalAlpha = i === last ? 0.85 : i === last - 1 ? 0.4 : 0.15; g.lineWidth = ((i === last ? 2.5 : i === last - 1 ? 1.5 : 1) * s) / k; g.beginPath(); g.moveTo(a.x, a.z); g.quadraticCurveTo(a.x + dx / 2 - dz * 0.12, a.z + dz / 2 + dx * 0.12, b.x, b.z); g.stroke(); }
    if (this.hover >= 0 && this.hover < notes) { const a = this.lots[this.hover]; g.strokeStyle = l.link; g.globalAlpha = 0.6; g.lineWidth = s / k; g.beginPath(); for (const j of this.model!.near[this.hover]) { g.moveTo(a.x, a.z); g.lineTo(this.lots[j].x, this.lots[j].z); } g.stroke(); }
    g.globalAlpha = 1;
  }
  private letter() {
    const m = this.model; if (!m) return;
    const k = Math.exp(this.glide.at.l), mid = this.mid, wanted = new Set<number>();
    if (k > 3 && !this.moving) this.lots.slice(0, m.notes).map((o, i) => ({ i, h: o.h, at: this.see(o.x, o.z) })).filter(({ at: [x, y] }) => Math.abs(x - mid.x) < mid.w / 2 && Math.abs(y - mid.y) < mid.h / 2).sort((a, b) => b.h - a.h).slice(0, 12).forEach(({ i }) => wanted.add(i));
    if (this.hover >= 0 && this.hover < m.notes) wanted.add(this.hover);
    if (this.live) wanted.delete(this.live.place);
    for (const key of [...this.names.all.keys()]) if (key.startsWith("n:") && !wanted.has(Number(key.slice(2)))) this.names.drop(key);
    for (const i of wanted) this.names.set(`n:${i}`, "note", m.names[i], [this.lots[i].x, 0, this.lots[i].z], i === this.hover ? 900 : 100 + this.lots[i].h, () => this.onNote(i), "Open in Obsidian");
    const tower = this.live && this.live.place >= m.notes ? `t:${TOWERS[this.live.place - m.notes].key}` : "", tags: Tag[] = [];
    for (const o of [...this.names.all.values()].sort((a, b) => b.rank - a.rank)) { if (o.key === tower) continue; const [x, y] = this.see(o.at[0], o.at[2]); tags.push({ key: o.key, x, y, w: o.w, h: o.h, over: o.kind === "space", gap: o.kind === "live" ? 22 : 5 }); }
    this.names.show(settle(tags, this.taken, this.lines, { x: mid.x - mid.w / 2, y: mid.y - mid.h / 2, w: mid.w, h: mid.h }, this.names.spots));
    this.names.move(([x, , z]) => this.see(x, z));
  }

  // ---- the hand --------------------------------------------------------------------------------------------------------------
  private resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight; if (!w || !h) return;
    const s = Math.min(2, devicePixelRatio); this.w = w; this.h = h; this.canvas.width = Math.round(w * s); this.canvas.height = Math.round(h * s);
    if (this.whole) { this.fit(); this.glide.cut(); } this.draw();
  }
  private pick(px: number, py: number, air: number) {
    let best = -1, near = Infinity; const k = Math.exp(this.glide.at.l);
    this.lots.forEach((o, i) => { const [x, y] = this.see(o.x, o.z), d = Math.hypot(x - px, y - py); if (d < o.r * k + air && d < near) { near = d; best = i; } });
    return best;
  }
  private hands() {
    const el = this.canvas, down = new Map<number, { x: number; y: number }>(); let moved = false;
    const on = <K extends keyof HTMLElementEventMap>(type: K, fn: (e: HTMLElementEventMap[K]) => void, o?: AddEventListenerOptions) => { el.addEventListener(type, fn, o); this.off.push(() => el.removeEventListener(type, fn, o)); };
    const at = (e: MouseEvent) => { const r = el.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
    on("pointerdown", (e) => { if (!down.size) moved = false; down.set(e.pointerId, at(e)); el.setPointerCapture(e.pointerId); });
    on("pointermove", (e) => {
      const was = down.get(e.pointerId), now = at(e);
      if (!was) { if (e.pointerType !== "touch") { const i = this.pick(now.x, now.y, 2); if (i !== this.hover) { this.hover = i; el.style.cursor = i >= 0 && i < (this.model?.notes ?? 0) ? "pointer" : ""; this.draw(); } } return; }
      if (!moved && Math.hypot(now.x - was.x, now.y - was.y) < 5) return;
      if (!moved) { moved = true; this.hover = -1; this.onHand(); }
      const other = [...down].find(([id]) => id !== e.pointerId)?.[1], { to } = this.glide;
      // One finger moves the plan; two also zoom it, around the finger that rests.
      if (other) { this.zoom(Math.max(0.5, Math.min(2, Math.hypot(now.x - other.x, now.y - other.y) / Math.max(1, Math.hypot(was.x - other.x, was.y - other.y)))), other.x, other.y); }
      else { const k = Math.exp(to.l), h = this.model?.plan.half ?? [200, 200]; to.x = Math.max(-h[0] * 1.3, Math.min(h[0] * 1.3, to.x - (now.x - was.x) / k)); to.z = Math.max(-h[1] * 1.3, Math.min(h[1] * 1.3, to.z - (now.y - was.y) / k)); this.whole = false; }
      down.set(e.pointerId, now); this.glide.cut(); this.moving = false; this.draw();
    });
    const up = (e: PointerEvent) => { const was = down.delete(e.pointerId); if (was && !moved && !down.size && e.type === "pointerup") { const p = at(e), i = this.pick(p.x, p.y, 6); if (i >= 0 && i < (this.model?.notes ?? 0)) this.onNote(i); } };
    on("pointerup", up); on("pointercancel", up); on("pointerleave", () => { if (!down.size && this.hover >= 0) { this.hover = -1; this.draw(); } });
    on("wheel", (e) => { e.preventDefault(); const p = at(e); this.onHand(); this.zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY * (e.deltaMode ? 16 : 1))) * (e.ctrlKey ? 0.012 : 0.0035)), p.x, p.y); }, { passive: false });
  }
  destroy() { cancelAnimationFrame(this.frame); this.w = 0; this.off.forEach((f) => f()); this.names.clear(); this.canvas.remove(); }
}
