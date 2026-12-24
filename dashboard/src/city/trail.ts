// Oni's way through the city as one smooth line. The newest stretch is clear, the one before it quiet, and all the rest a faint thread:
// ten quick steps cross each other, and only the last one matters.
import { BufferAttribute, BufferGeometry, CatmullRomCurve3, Color, DoubleSide, Mesh, ShaderMaterial, Vector2, Vector3 } from "three";
import { shared } from "./look";

const PER = 48, FADE = 0.5, RUN = 0.24;

export class Trail {
  readonly mesh: Mesh;
  private born: number[] = []; private last: Vector3[] = [];
  private uniforms = { uColour: { value: new Color() }, uSize: { value: new Vector2(1, 1) }, uTime: shared.uTime, uLast: { value: -99 }, uEdge: { value: 1e5 } };
  constructor() {
    this.mesh = new Mesh(new BufferGeometry(), new ShaderMaterial({
      uniforms: this.uniforms, transparent: true, depthTest: false, depthWrite: false, side: DoubleSide,
      vertexShader: /* glsl */`
        attribute vec3 after; attribute float side; attribute float born; attribute float back; uniform vec2 uSize; uniform float uTime, uLast; varying float vAlpha;
        vec2 dress(float n) { return n < 0.5 ? vec2(1.25, 0.85) : n < 1.5 ? vec2(0.75, 0.4) : vec2(0.5, 0.15); }  // half its width in px, and how solid
        void main() {
          vec2 how = mix(dress(max(0.0, back - 1.0)), dress(back), smoothstep(0.0, ${FADE.toFixed(2)}, uTime - uLast));
          vec4 a = projectionMatrix * viewMatrix * vec4(position, 1.0), b = projectionMatrix * viewMatrix * vec4(after, 1.0);
          vec2 way = normalize((b.xy / b.w - a.xy / a.w) * uSize + vec2(1e-5, 0.0));
          a.xy += vec2(-way.y, way.x) * side * how.x / uSize * 2.0 * a.w;
          gl_Position = a; vAlpha = uTime < born ? 0.0 : how.y;
        }`,
      fragmentShader: /* glsl */`uniform vec3 uColour; uniform float uEdge; varying float vAlpha; void main() { if (vAlpha < 0.01 || gl_FragCoord.x > uEdge) discard; gl_FragColor = vec4(uColour, vAlpha); \n#include <colorspace_fragment>\n }`,
    }));
    this.mesh.frustumCulled = false; this.mesh.renderOrder = 10; this.mesh.visible = false;
  }
  colour(c: string) { this.uniforms.uColour.value.set(c); }
  size(w: number, h: number) { this.uniforms.uSize.value.set(w, h); }
  /** The chat's edge: no old line runs under the chat, only the one that leads into it. */
  edge(x: number, ratio: number) { this.uniforms.uEdge.value = x * ratio; }
  /** Until when it still changes. */
  get busyUntil() { return (this.born.at(-1) ?? -99) + FADE; }
  /** The whole way so far. Hops that were there keep their age; `now` is when a new one starts, if it is happening `fresh`. */
  follow(at: Vector3[], now: number, fresh: boolean) {
    const p = at.filter((v, i) => !i || v.distanceToSquared(at[i - 1]) > 1);
    let same = 0; while (same < p.length && this.last[same]?.equals(p[same])) same++;
    this.born.length = Math.min(this.born.length, Math.max(0, same - 1)); this.last = p;
    while (this.born.length < p.length - 1) this.born.push(fresh && this.born.length === p.length - 2 ? now : -99);
    this.uniforms.uLast.value = this.born.at(-1) ?? -99; this.mesh.visible = p.length > 1;
    if (p.length < 2) return;
    const curve = new CatmullRomCurve3(p, false, "centripetal"), n = (p.length - 1) * PER, pos: number[] = [], after: number[] = [], side: number[] = [], born: number[] = [], back: number[] = [], index: number[] = [];
    const pts = Array.from({ length: n + 2 }, (_, i) => curve.getPoint(Math.min(1, i / n)));
    pts[n + 1].copy(pts[n]).multiplyScalar(2).sub(pts[n - 1]);
    for (let i = 0; i <= n; i++) {
      const hop = Math.min(p.length - 2, Math.floor(i / PER)), b = this.born[hop] + ((i - hop * PER) / PER) * RUN;
      for (const s of [-1, 1]) { pos.push(pts[i].x, pts[i].y, pts[i].z); after.push(pts[i + 1].x, pts[i + 1].y, pts[i + 1].z); side.push(s); born.push(b); back.push(p.length - 2 - hop); }
      if (i < n) { const k = i * 2; index.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
    }
    const g = new BufferGeometry(), set = (name: string, v: number[], by: number) => g.setAttribute(name, new BufferAttribute(new Float32Array(v), by));
    set("position", pos, 3); set("after", after, 3); set("side", side, 1); set("born", born, 1); set("back", back, 1); g.setIndex(index);
    this.mesh.geometry.dispose(); this.mesh.geometry = g;
  }
}
