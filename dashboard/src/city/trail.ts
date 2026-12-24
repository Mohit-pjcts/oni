// Oni's way through the city as one smooth line: bright and 2.5 px wide at the light, thinner and fainter where it has been.
import { BufferAttribute, BufferGeometry, CatmullRomCurve3, Color, DoubleSide, Mesh, ShaderMaterial, Vector2, Vector3 } from "three";
import { shared } from "./look";

const PER = 48, FADE = 4, RUN = 0.24;

export class Trail {
  readonly mesh: Mesh;
  private born: number[] = []; private last: Vector3[] = [];
  private uniforms = { uColour: { value: new Color() }, uSize: { value: new Vector2(1, 1) }, uTime: shared.uTime };
  constructor() {
    this.mesh = new Mesh(new BufferGeometry(), new ShaderMaterial({
      uniforms: this.uniforms, transparent: true, depthTest: false, depthWrite: false, side: DoubleSide,
      vertexShader: /* glsl */`
        attribute vec3 after; attribute float side; attribute float born; uniform vec2 uSize; uniform float uTime; varying float vAlpha;
        void main() {
          float age = uTime - born, bright = exp(-max(age, 0.0) / ${(FADE / 2.2).toFixed(2)});
          vec4 a = projectionMatrix * viewMatrix * vec4(position, 1.0), b = projectionMatrix * viewMatrix * vec4(after, 1.0);
          vec2 way = normalize((b.xy / b.w - a.xy / a.w) * uSize + vec2(1e-5, 0.0));
          a.xy += vec2(-way.y, way.x) * side * mix(0.55, 1.45, bright) / uSize * 2.0 * a.w;
          gl_Position = a; vAlpha = age < 0.0 ? 0.0 : mix(0.5, 1.0, bright);
        }`,
      fragmentShader: /* glsl */`uniform vec3 uColour; varying float vAlpha; void main() { if (vAlpha < 0.01) discard; gl_FragColor = vec4(uColour, vAlpha); \n#include <colorspace_fragment>\n }`,
    }));
    this.mesh.frustumCulled = false; this.mesh.renderOrder = 10; this.mesh.visible = false;
  }
  colour(c: string) { this.uniforms.uColour.value.set(c); }
  size(w: number, h: number) { this.uniforms.uSize.value.set(w, h); }
  /** Until when it still changes. */
  get busyUntil() { return (this.born.at(-1) ?? -99) + FADE; }
  /** The whole way so far. Hops that were there keep their age; `now` is when a new one starts, if it is happening `fresh`. */
  follow(at: Vector3[], now: number, fresh: boolean) {
    const p = at.filter((v, i) => !i || v.distanceToSquared(at[i - 1]) > 1);
    let same = 0; while (same < p.length && this.last[same]?.equals(p[same])) same++;
    this.born.length = Math.min(this.born.length, Math.max(0, same - 1)); this.last = p;
    while (this.born.length < p.length - 1) this.born.push(fresh && this.born.length === p.length - 2 ? now : -99);
    this.mesh.visible = p.length > 1;
    if (p.length < 2) return;
    const curve = new CatmullRomCurve3(p, false, "centripetal"), n = (p.length - 1) * PER, pos: number[] = [], after: number[] = [], side: number[] = [], born: number[] = [], index: number[] = [];
    const pts = Array.from({ length: n + 2 }, (_, i) => curve.getPoint(Math.min(1, i / n)));
    pts[n + 1].copy(pts[n]).multiplyScalar(2).sub(pts[n - 1]);
    for (let i = 0; i <= n; i++) {
      const hop = Math.min(p.length - 2, Math.floor(i / PER)), b = this.born[hop] + ((i - hop * PER) / PER) * RUN;
      for (const s of [-1, 1]) { pos.push(pts[i].x, pts[i].y, pts[i].z); after.push(pts[i + 1].x, pts[i + 1].y, pts[i + 1].z); side.push(s); born.push(b); }
      if (i < n) { const k = i * 2; index.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
    }
    const g = new BufferGeometry(), set = (name: string, v: number[], by: number) => g.setAttribute(name, new BufferAttribute(new Float32Array(v), by));
    set("position", pos, 3); set("after", after, 3); set("side", side, 1); set("born", born, 1); g.setIndex(index);
    this.mesh.geometry.dispose(); this.mesh.geometry = g;
  }
}
