// The one material everything in the 3D city is made of, and what all of its copies share.
import { Color, MeshLambertMaterial, type IUniform, type MeshLambertMaterialParameters } from "three";

/** Shared by every material: one write changes them all. */
export const shared: Record<string, IUniform> = {
  uBack: { value: new Color() }, uOni: { value: new Color() }, uWindow: { value: new Color() }, uLit: { value: new Color() }, uPoint: { value: new Color() },
  uNight: { value: 0 }, uTime: { value: 0 }, /** the clock of what moves by itself; it stands still while Oni works */ uLife: { value: 0 }, uCloud: { value: 0 }, uHalf: { value: 200 },
};

const FAR = /* glsl */`
  // By day the shadows of a few wide clouds cross the city, one in about a minute.
  if (uCloud * (1.0 - uNight) > 0.0) { vec2 sky = (vWorld.xz + vec2(uLife * 5.0, uLife * 1.6)) / 105.0; gl_FragColor.rgb *= 1.0 - 0.1 * uCloud * smoothstep(0.5, 0.68, cloud(sky) * 0.7 + cloud(sky * 2.3 + 7.0) * 0.3); }
  // Away from the city everything goes over into the page's own ground, so the model has no edge.
  float away = smoothstep(1.35, 2.75, length(vWorld.xz * vec2(1.0, vWorld.z < 0.0 ? 0.92 : 1.0)) / uHalf);
  gl_FragColor.rgb = mix(gl_FragColor.rgb, uBack, away);`;

const CLOUD = /* glsl */`
  float spot(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
  float cloud(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f); return mix(mix(spot(i), spot(i + vec2(1.0, 0.0)), f.x), mix(spot(i + vec2(0.0, 1.0)), spot(i + 1.0), f.x), f.y); }`;

/** `kind`: a house has windows and answers to Oni and the pointer; a ghost is the same house seen through; plain is all the rest. */
export function material(kind: "house" | "ghost" | "plain", more: MeshLambertMaterialParameters = {}): MeshLambertMaterial {
  const m = new MeshLambertMaterial({ ...more, ...(kind === "ghost" ? { transparent: true, depthWrite: false } : {}) }), house = kind !== "plain";
  m.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, shared);
    s.vertexShader = s.vertexShader
      .replace("#include <common>", `#include <common>\nvarying vec3 vWorld;${house ? "\nattribute vec3 aDim; attribute vec4 aState; attribute vec2 aLook; varying vec3 vPos; varying vec3 vFace; varying vec4 vState; varying vec2 vLook; varying vec3 vDim;" : ""}`)
      .replace("#include <project_vertex>", `#include <project_vertex>
        vec4 worldAt = vec4(transformed, 1.0);
        #ifdef USE_INSTANCING
          worldAt = instanceMatrix * worldAt;
        #endif
        vWorld = (modelMatrix * worldAt).xyz;${house ? "\nvPos = position * aDim; vFace = normal; vState = aState; vLook = aLook; vDim = aDim;" : ""}`);
    s.fragmentShader = s.fragmentShader
      .replace("#include <common>", `#include <common>\nvarying vec3 vWorld; uniform vec3 uBack; uniform float uHalf, uNight, uLife, uCloud;${CLOUD}${house ? /* glsl */`
        varying vec3 vPos; varying vec3 vFace; varying vec4 vState; varying vec2 vLook; varying vec3 vDim;
        uniform vec3 uOni, uWindow, uLit, uPoint;
        float dice(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
        // How much of this spot is window. Small windows melt into an even tone before they could flicker.
        float panes(vec2 at, float share, out float on) {
          vec2 cell = vec2(1.45, 2.0), g = at / cell, i = floor(g), f = fract(g), w = max(fwidth(g), vec2(1e-4));
          vec2 a = smoothstep(vec2(0.2, 0.24) - w, vec2(0.2, 0.24) + w, f) * (1.0 - smoothstep(vec2(0.8, 0.78) - w, vec2(0.8, 0.78) + w, f));
          float d = dice(i + floor(vLook.y * 997.0) + dot(vFace.xz, vec2(17.0, 31.0))), is = step(d, share);
          // Somewhere a few people come home or go to bed: every group of windows draws its lights anew every few minutes, and fades over.
          vec2 room = floor(i / vec2(3.0, 2.0)); float turn = uLife / 110.0 + dice(room * 3.1 + vLook.y * 53.0), k = floor(turn), soft = min(1.0, fract(turn) * 137.0);
          vec2 lamp = i * 1.7 + vLook.y * 131.0 + 7.0; on = mix(step(dice(lamp + (k - 1.0) * 5.3), 0.72), step(dice(lamp + k * 5.3), 0.72), soft);
          float blur = smoothstep(0.55, 1.3, max(w.x, w.y));
          on = mix(on, 0.72, blur);
          return mix(a.x * a.y * is, share * 0.32, blur);
        }` : ""}`)
      .replace("#include <opaque_fragment>", house ? /* glsl */`
        float up = step(0.5, vFace.y), shade = dot(outgoingLight, vec3(0.333)) / max(0.05, dot(diffuseColor.rgb, vec3(0.333)));
        // Feet of buildings are darker, as in a model under a lamp.
        outgoingLight *= mix(mix(0.74, 1.0, smoothstep(0.0, 9.0, vPos.y)), 1.03, up);
        float on = 0.0, glass = panes(vec2(dot(vPos.xz, vec2(-vFace.z, vFace.x)) + 40.0 * 1.45 + 0.72, vPos.y - 1.0), vLook.x, on) * (1.0 - up) * step(1.1, vPos.y);
        vec3 pane = mix(uWindow * (0.55 + 0.45 * shade), mix(uWindow * 0.8, uLit * (vDim.y > 1.5 ? 0.7 : 0.88), on), uNight);
        vec3 body = mix(outgoingLight, uPoint * (0.5 + 0.4 * shade), vState.z * 0.42);
        // Where Oni is, the building keeps its own stone: a breath of magenta on the walls, more on the roof, and all of it in the windows.
        body = mix(body, uOni * (0.5 + 0.5 * shade), vState.y * mix(0.18, 0.5, up));
        pane = mix(pane, uOni, vState.y);
        outgoingLight = mix(body, pane, glass * mix(mix(0.72, 0.92, uNight), 1.0, vState.y));
        ${kind === "ghost" ? "if (vState.x > 0.995) discard; diffuseColor.a = vState.x;" : "if (vState.x < 0.995) discard;"}
        #include <opaque_fragment>` : "#include <opaque_fragment>")
      .replace("#include <colorspace_fragment>", `${FAR}\n#include <colorspace_fragment>`);
  };
  m.customProgramCacheKey = () => `city-${kind}`;
  return m;
}
