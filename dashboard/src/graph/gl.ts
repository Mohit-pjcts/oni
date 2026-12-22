// The few things a map needs from the graphics card: one picture (the land), thin lines and round or square marks. Written by hand
// because a general engine was the largest thing this page downloaded, for three draw calls.

export type Rgb = [number, number, number];
/** Straight pieces, x0 y0 x1 y1 each, in map units. */
export interface Lines { at: number[]; width: number; color: Rgb; alpha: number }
/** x, y, radius each. A ring is hollow. */
export interface Marks { at: number[]; shape: "disc" | "ring" | "square"; color: Rgb; alpha: number }
export interface Scene { picture: { image: HTMLCanvasElement; x: number; y: number; width: number; height: number } | null; lines: Lines[]; marks: Marks[] }

const HEAD = `#version 300 es
precision highp float;
uniform vec3 view; uniform vec2 size; uniform float dpr;
vec4 clip(vec2 px) { return vec4(px.x / size.x * 2.0 - 1.0, 1.0 - px.y / size.y * 2.0, 0.0, 1.0); }
`;
const FRAG = `#version 300 es
precision highp float;
uniform vec4 color; out vec4 ink;
`;
const PICTURE: [string, string] = [`${HEAD} in vec2 corner; uniform vec4 box; out vec2 uv;
void main() { uv = corner; gl_Position = clip(view.xy + (box.xy + corner * box.zw) * view.z); }`,
`#version 300 es
precision highp float;
uniform sampler2D land; in vec2 uv; out vec4 ink;
void main() { ink = texture(land, uv); }`];
// A line keeps its width in map units as you come closer, but never gets thinner than a hair: below that it fades instead.
const LINE: [string, string] = [`${HEAD} in vec2 corner; in vec4 ends; uniform float width; out float off; out float half_; out float fade;
void main() {
  vec2 a = view.xy + ends.xy * view.z, b = view.xy + ends.zw * view.z, d = normalize(b - a + vec2(1e-6, 0.0)), n = vec2(-d.y, d.x);
  float w = width * view.z, least = 0.8; fade = min(1.0, w / least); half_ = max(w, least) * 0.5;
  off = (corner.y * 2.0 - 1.0) * (half_ + 1.0);
  gl_Position = clip(mix(a, b, corner.x) + n * off);
}`, `${FRAG} uniform float dpr; in float off; in float half_; in float fade;
void main() { ink = color * fade * clamp((half_ - abs(off)) * dpr + 0.5, 0.0, 1.0); }`];
const MARK: [string, string] = [`${HEAD} in vec2 corner; in vec3 place; out vec2 off; out float r;
void main() { r = place.z * view.z; off = (corner * 2.0 - 1.0) * (r + 1.5); gl_Position = clip(view.xy + place.xy * view.z + off); }`,
`${FRAG} uniform float dpr; uniform int shape; in vec2 off; in float r;
void main() {
  float d = shape == 2 ? max(abs(off.x), abs(off.y)) - r : length(off) - r;
  if (shape == 1) d = abs(d + 0.5) - max(0.65, r * 0.15);
  ink = color * clamp(0.5 - d * dpr, 0.0, 1.0);
}`];

interface Program { it: WebGLProgram; at: (name: string) => WebGLUniformLocation | null }
interface Batch { vao: WebGLVertexArrayObject; buffer: WebGLBuffer; count: number }

/** Asked on a canvas of its own, because a drawing surface cannot be made plainer afterwards. */
function drawnByProcessor(): boolean {
  const gl = document.createElement("canvas").getContext("webgl2"), info = gl?.getExtension("WEBGL_debug_renderer_info");
  const name = gl ? String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : "";
  gl?.getExtension("WEBGL_lose_context")?.loseContext();
  return /swiftshader|llvmpipe|softpipe|basic render|software/i.test(name);
}

export class MapGL {
  private gl: WebGL2RenderingContext;
  private programs!: { picture: Program; line: Program; mark: Program };
  private quad!: WebGLBuffer;
  private scene: Scene | null = null;
  private ready: { texture: WebGLTexture | null; picture: Batch; lines: Batch[]; marks: Batch[] } | null = null;
  private width = 1;
  private height = 1;
  private dpr = 1;
  /** No graphics hardware: the processor draws every pixel while the page waits, so a plainer picture, and no flights. */
  readonly weak: boolean;
  /** Called when the browser gave the drawing surface back after taking it away (sleep, another heavy page). */
  onRestore: (() => void) | null = null;

  constructor(readonly canvas: HTMLCanvasElement) {
    const wish = { alpha: true, premultipliedAlpha: true, powerPreference: "low-power" } as const;
    this.weak = drawnByProcessor();
    const gl = canvas.getContext("webgl2", { ...wish, antialias: !this.weak });
    if (!gl) throw new Error("this browser has no WebGL 2");
    this.gl = gl;
    this.start();
    canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
    canvas.addEventListener("webglcontextrestored", () => { this.ready = null; this.start(); this.onRestore?.(); });
  }

  private start(): void {
    const gl = this.gl;
    const make = ([vertex, fragment]: [string, string]): Program => {
      const it = gl.createProgram();
      for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]] as const) {
        const shader = gl.createShader(type)!;
        gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(it, shader);
      }
      gl.bindAttribLocation(it, 0, "corner"); gl.bindAttribLocation(it, 1, "ends"); gl.bindAttribLocation(it, 1, "place");
      gl.linkProgram(it);
      if (!gl.getProgramParameter(it, gl.LINK_STATUS) && !gl.isContextLost()) throw new Error(gl.getProgramInfoLog(it) ?? "the map's shaders did not compile");
      const seen = new Map<string, WebGLUniformLocation | null>();
      return { it, at: (name) => { if (!seen.has(name)) seen.set(name, gl.getUniformLocation(it, name)); return seen.get(name)!; } };
    };
    this.programs = { picture: make(PICTURE), line: make(LINE), mark: make(MARK) };
    this.quad = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    if (this.scene) this.setScene(this.scene);
  }

  resize(width: number, height: number, dpr: number): void {
    this.width = width; this.height = height; this.dpr = dpr = this.weak ? 1 : dpr;
    this.canvas.width = Math.round(width * dpr); this.canvas.height = Math.round(height * dpr);
  }

  private batch(values: number[], per: number): Batch {
    const gl = this.gl, vao = gl.createVertexArray(), buffer = gl.createBuffer();
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, this.quad); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    if (per) {
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(values), gl.STATIC_DRAW);
      gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, per, gl.FLOAT, false, 0, 0); gl.vertexAttribDivisor(1, 1);
    }
    gl.bindVertexArray(null);
    return { vao, buffer, count: per ? values.length / per : 1 };
  }

  private forget(): void {
    const { gl, ready } = this;
    if (!ready) return;
    for (const b of [ready.picture, ...ready.lines, ...ready.marks]) { gl.deleteVertexArray(b.vao); gl.deleteBuffer(b.buffer); }
    gl.deleteTexture(ready.texture);
    this.ready = null;
  }

  setScene(scene: Scene): void {
    const gl = this.gl;
    this.scene = scene;
    this.forget();
    let texture: WebGLTexture | null = null;
    if (scene.picture) {
      texture = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, scene.picture.image);
      gl.generateMipmap(gl.TEXTURE_2D);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
      for (const wrap of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, wrap, gl.CLAMP_TO_EDGE);
    }
    this.ready = { texture, picture: this.batch([], 0), lines: scene.lines.map((l) => this.batch(l.at, 4)), marks: scene.marks.map((m) => this.batch(m.at, 3)) };
  }

  draw(view: { x: number; y: number; s: number }): void {
    const { gl, scene, ready } = this;
    gl.viewport(0, 0, this.canvas.width, this.canvas.height);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    if (!scene || !ready) return;
    const begin = (p: Program) => {
      gl.useProgram(p.it);
      gl.uniform3f(p.at("view"), view.x, view.y, view.s); gl.uniform2f(p.at("size"), this.width, this.height); gl.uniform1f(p.at("dpr"), this.dpr);
    };
    const ink = (p: Program, [r, g, b]: Rgb, a: number) => gl.uniform4f(p.at("color"), (r / 255) * a, (g / 255) * a, (b / 255) * a, a);
    const { picture, line, mark } = this.programs;
    if (scene.picture) {
      const { x, y, width, height } = scene.picture;
      begin(picture); gl.uniform4f(picture.at("box"), x, y, width, height);
      gl.bindTexture(gl.TEXTURE_2D, ready.texture); gl.bindVertexArray(ready.picture.vao);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    begin(line);
    scene.lines.forEach((l, i) => {
      gl.uniform1f(line.at("width"), l.width); ink(line, l.color, l.alpha);
      gl.bindVertexArray(ready.lines[i].vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, ready.lines[i].count);
    });
    begin(mark);
    scene.marks.forEach((m, i) => {
      gl.uniform1i(mark.at("shape"), ["disc", "ring", "square"].indexOf(m.shape)); ink(mark, m.color, m.alpha);
      gl.bindVertexArray(ready.marks[i].vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, ready.marks[i].count);
    });
    gl.bindVertexArray(null);
  }

  destroy(): void {
    this.forget();
    this.gl.getExtension("WEBGL_lose_context")?.loseContext();
    this.canvas.remove();
  }
}
