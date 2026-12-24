// What the 3D city and the flat plan have in common: what the main screen asks of them, how their camera moves, and the names on them.
import type { Look } from "./colours";
import type { Box, Line, Spot } from "./labels";
import type { CityModel } from "./model";

export interface Insets { top: number; right: number; bottom: number; left: number }
export interface View {
  /** After every frame. */ onView: () => void; /** The user took hold of the city. */ onHand: () => void;
  onNote: (note: number) => void; onSpace: (space: string) => void; onSlow: () => void;
  /** The line to the chat, in window pixels, and what the markers cover: names keep off both. */
  lines: Line[]; taken: Box[];
  setCity(model: CityModel): void; setLook(look: Look): void; setInsets(i: Insets): void; keepMoving(on: boolean): void;
  setOni(route: number[], live: { place: number; tool: boolean; text: string } | null, fresh: boolean): void;
  /** Where a place's marker goes in the window. */ project(place: number): [number, number]; inSight(place: number): boolean;
  overview(): void; close(place: number): void; hold(places: number[]): void; district(space: string): void; zoom(by: number): void;
  makeRoom(): void; remeasure(): void; destroy(): void;
}

type Where = { x: number; z: number; l: number };
/** Three springs that never overshoot, so a flight can be sent somewhere else half way without a jolt. `l` is a logarithm: zooming feels even. */
export class Glide {
  readonly at: Where; readonly to: Where; private v: Where = { x: 0, z: 0, l: 0 };
  constructor(l: number) { this.at = { x: 0, z: 0, l }; this.to = { x: 0, z: 0, l }; }
  cut() { Object.assign(this.at, this.to); this.v = { x: 0, z: 0, l: 0 }; }
  still() { this.v.x = this.v.z = 0; }
  /** True once it has arrived. */
  step(dt: number): boolean {
    const w = 5.2, k = Math.exp(-w * dt); let rest = true;
    for (const c of ["x", "z", "l"] as const) {
      const d = this.at[c] - this.to[c], q = (this.v[c] + w * d) * dt; this.v[c] = (this.v[c] - w * q) * k; this.at[c] = this.to[c] + (d + q) * k;
      if (Math.abs(this.at[c] - this.to[c]) > (c === "l" ? 0.0006 : 0.05)) rest = false;
    }
    if (rest) this.cut();
    return rest;
  }
}

type Kind = "space" | "tool" | "note" | "live";
export type At = [number, number, number];
export interface Name { key: string; kind: Kind; text: string; at: At; el: HTMLElement; w: number; h: number; rank: number; on: boolean; first?: number }

/** The names on the city: real page text, so it is sharp, can be tabbed to and is read out. */
export class Names {
  readonly all = new Map<string, Name>(); spots = new Map<string, Spot>();
  constructor(private host: HTMLElement) {}
  set(key: string, kind: Kind, text: string, at: At, rank: number, press?: () => void, hint?: string): Name {
    let o = this.all.get(key);
    if (!o) {
      const el = document.createElement(press ? "button" : "span"); el.className = `city-name city-name-${kind}`; if (press) { el.addEventListener("click", press); (el as HTMLButtonElement).type = "button"; }
      if (hint) el.title = hint;
      this.host.appendChild(el); o = { key, kind, text: "", at, el, w: 0, h: 0, rank, on: false }; this.all.set(key, o);
    }
    o.at = at; o.rank = rank;
    if (o.text !== text) { o.text = text; o.el.textContent = text; o.w = o.el.offsetWidth; o.h = o.el.offsetHeight; }
    return o;
  }
  drop(key: string) { const o = this.all.get(key); if (o) { o.el.remove(); this.all.delete(key); this.spots.delete(key); } }
  clear() { this.all.forEach((o) => o.el.remove()); this.all.clear(); this.spots.clear(); }
  measure() { for (const o of this.all.values()) { o.w = o.el.offsetWidth; o.h = o.el.offsetHeight; } }
  show(spots: Map<string, Spot>) { this.spots = spots; for (const o of this.all.values()) { const on = spots.has(o.key); if (on !== o.on) { o.on = on; o.el.classList.toggle("is-on", on); } } }
  move(see: (at: At) => readonly number[]) { for (const o of this.all.values()) { const s = this.spots.get(o.key); if (!s) continue; const [x, y] = see(o.at); o.el.style.transform = `translate(${(x + s.dx).toFixed(1)}px, ${(y + s.dy).toFixed(1)}px)`; } }
}
