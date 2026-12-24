// The city's colours by day (Stone) and by night (Graphite), and the one material everything in it is made of.
import { Color, MeshLambertMaterial, type IUniform, type MeshLambertMaterialParameters } from "three";

export interface Look {
  dark: boolean; back: string; land: string; street: string; pave: string; house: string; house2: string; tower: string; window: string; lit: string;
  water: string; hill: string; far: string; tree: string; bridge: string; ripple: string; lawn: string; oni: string; tool: string; point: string; link: string;
  sky: string; bounce: string; sky_: number; sun: string; sun_: number;
}
export const DAY: Look = {
  dark: false, back: "#f4f1ea", land: "#e3ddd0", street: "#d5cdbd", pave: "#ece7dc", house: "#f3ebdd", house2: "#dccfb9", tower: "#f8f2e7", window: "#77706a", lit: "#77706a",
  water: "#c6dbe6", hill: "#dcd8c6", far: "#e6e0d4", tree: "#a9b494", bridge: "#8f867a", ripple: "#e9f1f4", lawn: "#c3c9ab", oni: "#970054", tool: "#fff3f8", point: "#24231f", link: "#514c44",
  sky: "#ffffff", bounce: "#d9cfbd", sky_: 2.02, sun: "#fff1dc", sun_: 1.7,
};
export const NIGHT: Look = {
  dark: true, back: "#141516", land: "#1d1f21", street: "#2b2e31", pave: "#1f2224", house: "#5a5c5f", house2: "#47494c", tower: "#6b6d71", window: "#1b1d1f", lit: "#ffedc9",
  water: "#121a21", hill: "#25292a", far: "#2a2d30", tree: "#2f3832", bridge: "#8a8f95", ripple: "#2b3742", lawn: "#28312a", oni: "#ff80bc", tool: "#fff1cd", point: "#f3f2ed", link: "#bfc1c4",
  sky: "#e2e4e8", bounce: "#3d3e41", sky_: 1.75, sun: "#e4e8ee", sun_: 1.35,
};

/** Shared by every material: one write changes them all. */
export const shared: Record<string, IUniform> = {
  uBack: { value: new Color() }, uOni: { value: new Color() }, uWindow: { value: new Color() }, uLit: { value: new Color() }, uTool: { value: new Color() }, uPoint: { value: new Color() },
  uNight: { value: 0 }, uTime: { value: 0 }, uHalf: { value: 200 },
};

const FAR = /* glsl */`
  // Away from the city everything goes over into the page's own ground, so the model has no edge.
  float away = smoothstep(1.35, 2.75, length(vWorld.xz * vec2(1.0, vWorld.z < 0.0 ? 0.92 : 1.0)) / uHalf);
  gl_FragColor.rgb = mix(gl_FragColor.rgb, uBack, away);`;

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
      .replace("#include <common>", `#include <common>\nvarying vec3 vWorld; uniform vec3 uBack; uniform float uHalf;${house ? /* glsl */`
        varying vec3 vPos; varying vec3 vFace; varying vec4 vState; varying vec2 vLook; varying vec3 vDim;
        uniform vec3 uOni, uWindow, uLit, uTool, uPoint; uniform float uNight;
        float dice(vec2 p) { vec3 q = fract(vec3(p.xyx) * 0.1031); q += dot(q, q.yzx + 33.33); return fract((q.x + q.y) * q.z); }
        // How much of this spot is window. Small windows melt into an even tone before they could flicker.
        float panes(vec2 at, float share, out float on) {
          vec2 cell = vec2(1.45, 2.0), g = at / cell, i = floor(g), f = fract(g), w = max(fwidth(g), vec2(1e-4));
          vec2 a = smoothstep(vec2(0.2, 0.24) - w, vec2(0.2, 0.24) + w, f) * (1.0 - smoothstep(vec2(0.8, 0.78) - w, vec2(0.8, 0.78) + w, f));
          float d = dice(i + floor(vLook.y * 997.0) + dot(vFace.xz, vec2(17.0, 31.0))), is = step(d, share);
          on = step(dice(i * 1.7 + vLook.y * 131.0 + 7.0), 0.72);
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
        pane = mix(pane, uTool, vState.w);
        vec3 body = mix(outgoingLight, uPoint * (0.5 + 0.4 * shade), vState.z * 0.42);
        body = mix(body, uOni * mix(0.62 + 0.5 * shade, 0.45 + 0.55 * shade, uNight), vState.y);
        pane = mix(pane, mix(vec3(0.9, 0.62, 0.76), vec3(0.16, 0.03, 0.09), uNight), vState.y * (1.0 - vState.w) * 0.85);
        outgoingLight = mix(body, pane, glass * mix(0.72, 0.92, uNight));
        ${kind === "ghost" ? "if (vState.x > 0.995) discard; diffuseColor.a = vState.x;" : "if (vState.x < 0.995) discard;"}
        #include <opaque_fragment>` : "#include <opaque_fragment>")
      .replace("#include <colorspace_fragment>", `${FAR}\n#include <colorspace_fragment>`);
  };
  m.customProgramCacheKey = () => `city-${kind}`;
  return m;
}
