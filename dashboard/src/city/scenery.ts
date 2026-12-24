// Everything around the city that means nothing: harbour, hills, bridge, boats, trees, outskirts. It has no names and no lit
// windows and is never magenta, so it cannot be taken for a note.
import { BoxGeometry, BufferAttribute, BufferGeometry, Color, ExtrudeGeometry, Group, IcosahedronGeometry, InstancedMesh, LineBasicMaterial, LineSegments, Matrix4, Mesh, PlaneGeometry, Quaternion, Shape, ShapeGeometry, Vector3, type Material } from "three";
import { chance, middle, within, type CityPlan, type Pt } from "./plan";
import type { Look } from "./colours";
import { material } from "./look";
import { Solid } from "./shapes";

const UP = new Vector3(0, 1, 0);
const flat = (p: readonly Pt[]) => { const s = new Shape(); p.forEach(([x, z], i) => (i ? s.lineTo(x, -z) : s.moveTo(x, -z))); return s; };

/** Several flat shapes at one height as one mesh. */
export function ground(shapes: (readonly Pt[])[], y: number, m: Material): Mesh {
  const g = new ShapeGeometry(shapes.map(flat)); g.rotateX(-Math.PI / 2); g.translate(0, y, 0);
  const mesh = new Mesh(g, m); mesh.receiveShadow = true; return mesh;
}

export interface Scenery { group: Group; move: (t: number) => void; colour: (l: Look) => void }

export function scenery(plan: CityPlan): Scenery {
  const group = new Group(), [a, b] = plan.half, m = { water: material("plain"), land: material("plain"), street: material("plain"), pave: material("plain"), hill: material("plain", { vertexColors: true }), far: material("plain"), tree: material("plain"), bridge: material("plain"), ripple: material("plain"), lawn: material("plain"), cable: new LineBasicMaterial({ transparent: true, opacity: 0.8 }) };
  const put = (mesh: Mesh, casts = false, receives = true) => { mesh.castShadow = casts; mesh.receiveShadow = receives; group.add(mesh); return mesh; };

  // Where the shore is: `near` tells whether a point lies on the city's ground, or within a share more of it.
  const near = (x: number, z: number, k = 1) => within(plan.outline, x / k, z / k), front = (x: number) => { let z = 0; while (near(x, z + 1)) z++; return z; };
  // Water, and the land in it: the city's own quay, the mainland behind it, and the shore across the water.
  const sea = new PlaneGeometry(2600, 2600); sea.rotateX(-Math.PI / 2); sea.translate(0, -3.2, 0); put(new Mesh(sea, m.water));
  const wavy = (from: Pt, to: Pt, n: number, by: number, salt: number): Pt[] => Array.from({ length: n + 1 }, (_, i) => { const t = i / n, off = (chance(`${i}`, salt) - 0.5) * by * Math.sin(Math.PI * Math.min(1, Math.max(0, t))); return [from[0] + (to[0] - from[0]) * t + off * 0.6, from[1] + (to[1] - from[1]) * t + off]; });
  const mainland: Pt[] = [[-1200, -1200], [1200, -1200], [1200, b * 0.62], ...wavy([a * 3, b * 0.6], [a * 1.24, b * 0.32], 7, 26, 5), [a * 0.7, 0], [-a * 0.6, -b * 0.55], ...wavy([-a * 1.05, -b * 0.86], [-a * 3.4, -b * 0.62], 9, 34, 9), [-1200, -b * 0.7]];
  const across: Pt[] = [[-1200, b * 0.45], ...wavy([-a * 3.2, b * 0.5], [-a * 1.95, b * 0.86], 5, 22, 3), [-a * 1.6, b * 1.14], ...wavy([-a * 1.5, b * 1.34], [-a * 1.7, b * 2.2], 5, 18, 13), [-1200, b * 2.6]];
  // Two landing stages in front, so the quay is a harbour and not just an edge.
  const pier = (x: number, z: number, w: number, d: number): Pt[] => [[x - w / 2, z - d / 2], [x + w / 2, z - d / 2], [x + w / 2, z + d / 2], [x - w / 2, z + d / 2]];
  const stages = [[-a * 0.4, 11, 46], [-a * 0.08, 11, 40]].map(([x, w, d]) => pier(x, front(x) + d / 2 - 4, w, d));
  for (const p of [mainland, across, plan.quay, ...stages]) {
    const g = new ExtrudeGeometry(flat(p), { depth: 3.2, bevelEnabled: false }); g.rotateX(-Math.PI / 2); g.translate(0, -3.2, 0); put(new Mesh(g, m.land), true);
  }
  group.add(ground([plan.outline], 0.06, m.street));
  // Each block of houses stands on its pavement; what is left between them are the streets.
  group.add(ground(plan.districts.flatMap((d) => d.blocks), 0.16, m.pave));
  group.add(ground([plan.downtown], 0.12, m.pave));
  // Downtown: two boulevards cross between the towers at a round garden, with a few low halls that hide nothing.
  const strip = (dx: number, dz: number, w: number): Pt[] => { const l = Math.hypot(dx, dz), nx = (-dz / l) * w, nz = (dx / l) * w; let k = 1; while (within(plan.downtown, dx * k, dz * k) && within(plan.downtown, -dx * k, -dz * k)) k += 0.02; k -= 0.01; return [[dx * k + nx, dz * k + nz], [-dx * k + nx, -dz * k + nz], [-dx * k - nx, -dz * k - nz], [dx * k - nx, dz * k - nz]]; };
  const round = (r: number): Pt[] => Array.from({ length: 48 }, (_, i): Pt => [Math.cos((i / 48) * 2 * Math.PI) * r, Math.sin((i / 48) * 2 * Math.PI) * r]);
  group.add(ground([strip(42, 28, 3.6), strip(-42, 28, 3.6)], 0.15, m.street), ground([round(15.5)], 0.18, m.street), ground([round(12)], 0.21, m.lawn));
  const halls = new Solid(); for (const [x, z, w, d, h] of [[-31, -1, 9, 6, 3.2], [-29, 9, 7, 6, 4.4], [31, -1, 9, 6, 4.2], [29, 9, 7, 6, 3], [-7, -21.5, 8, 5, 3.4], [6, -22, 9, 5, 2.8], [-8, 24, 8, 5, 2.6], [5, 24.5, 9, 5, 3.4]]) halls.box(x, z, w, d, 0, h);
  put(new Mesh(halls.done(), m.far), true);

  // Hills behind the city, in layers like the card of an architect's model.
  const hills = new Solid();
  for (const [i, [x, z, r, h]] of ([[-a * 1.7, -b * 1.5, 150, 46], [-a * 0.7, -b * 1.72, 140, 62], [a * 0.35, -b * 1.78, 150, 54], [a * 1.35, -b * 1.62, 165, 68], [a * 2.6, -b * 1.3, 150, 48], [-a * 3, -b * 1.35, 150, 36], [-a * 2.9, b * 1.3, 105, 30]] as [number, number, number, number][]).entries()) {
    const layers = Math.round(h / 5);
    for (let l = 0; l < layers; l++) {
      const s = (1 - l / layers) ** 0.72, lift = l / layers;
      hills.tint(0.93 + 0.1 * lift).prism(Array.from({ length: 44 }, (_, k): Pt => { const t = (k / 44) * 2 * Math.PI, w = 1 + 0.13 * Math.sin(t * 2 + i * 1.7 + lift) + 0.08 * Math.sin(t * 3 - i + lift * 2) + 0.04 * Math.sin(t * 5 + i * 3); return [x + lift * 14 * Math.sin(i * 2.1) + Math.cos(t) * r * s * w, z + Math.sin(t) * r * 0.62 * s * w]; }), l * 5, l * 5 + 5);
    }
  }
  put(new Mesh(hills.done(), m.hill), true);

  // Outskirts: plain low blocks, the colour of the land.
  const spots: { x: number; z: number; w: number; d: number; h: number; turn: number }[] = [];
  const lay = (x0: number, x1: number, z0: number, z1: number, turn: number, on: (x: number, z: number) => boolean) => {
    for (let x = x0; x < x1; x += 13) for (let z = z0; z < z1; z += 13) { const id = `${x}|${z}`, k = chance(id, 1); if (k > 0.62 || !on(x, z)) continue; spots.push({ x: x + 3 * chance(id, 2), z: z + 3 * chance(id, 3), w: 6 + 4 * chance(id, 4), d: 6 + 4 * chance(id, 5), h: 2.2 + 4.5 * chance(id, 6) ** 2, turn }); }
  };
  const off = (x: number, z: number) => !near(x, z, 1.09);
  lay(-a * 2.1, a * 2.4, -b * 1.3, -b * 0.95, 0.12, off); lay(a * 1.16, a * 2.6, -b * 0.95, b * 0.22, -0.2, off); lay(-a * 3, -a * 1.75, b * 1.02, b * 1.9, 0.3, () => true);
  const at = new Matrix4(), turn = new Quaternion(), box = new BoxGeometry(1, 1, 1); box.translate(0, 0.5, 0);
  const far = new InstancedMesh(box, m.far, spots.length);
  spots.forEach((s, i) => far.setMatrixAt(i, at.compose(new Vector3(s.x, 0, s.z), turn.setFromAxisAngle(UP, s.turn), new Vector3(s.w, s.h, s.d)))); put(far, true);

  // Trees: on empty plots, along the avenues, and in loose groups on the hills' feet.
  const trees = [...plan.trees];
  for (const [k, d] of [{ ground: plan.downtown }, ...plan.districts].entries()) {
    const [cx, cz] = middle(d.ground);
    d.ground.forEach(([x, z], i) => { const id = `${k}|${i}`; if (chance(id) < 0.72 && near(x, z, 0.98)) trees.push({ x: x + (cx - x) * 0.012, z: z + (cz - z) * 0.012, r: 0.95 + 0.7 * chance(id, 2) }); });
  }
  for (let i = 0; i < 26; i++) { const t = i * 2.4, r = 10.5 * Math.sqrt(chance(`g${i}`)); trees.push({ x: Math.cos(t) * r, z: Math.sin(t) * r, r: 1 + 0.8 * chance(`g${i}`, 1) }); }
  for (const [dx, dz] of [[42, 28], [-42, 28], [42, -28], [-42, -28]]) for (let i = 0; i < 5; i++) for (const s of [-1, 1]) { const t = 0.4 + i * 0.15; trees.push({ x: dx * t - (dz / 50.5) * 5.4 * s, z: dz * t + (dx / 50.5) * 5.4 * s, r: 1.15 }); }
  for (let i = 0; i < 260; i++) { const x = (chance(`w${i}`) - 0.42) * a * 5, z = -b * (0.98 + 0.75 * chance(`w${i}`, 2)); if (off(x, z)) trees.push({ x, z, r: 1.8 + 2.2 * chance(`w${i}`, 3) }); }
  const ball = new InstancedMesh(new IcosahedronGeometry(1, 1), m.tree, trees.length);
  trees.forEach((t, i) => ball.setMatrixAt(i, at.compose(new Vector3(t.x, t.r * 0.95, t.z), turn.setFromAxisAngle(UP, t.x), new Vector3(t.r, t.r * 1.15, t.r)))); put(ball, true);

  // The bridge to the other shore: two pylons, a deck, and its cables as thin lines.
  let k0 = 0.7; while (near(-a * k0, b * 0.72 * k0)) k0 += 0.01;
  const from: Pt = [-a * (k0 - 0.03), b * 0.72 * (k0 - 0.03)], to: Pt = [-a * 1.72, b * 1.24], long = Math.hypot(to[0] - from[0], to[1] - from[1]), way = Math.atan2(to[1] - from[1], to[0] - from[0]);
  const deck = new Solid().box(long / 2, 0, long + 12, 5, 2.4, 3.6), lines: number[] = [];
  for (const k of [0.27, 0.73]) {
    const x = long * k; deck.box(x, -3.4, 2, 1.5, -3, 38).box(x, 3.4, 2, 1.5, -3, 38).box(x, 0, 2, 8, 30, 32);
    for (const side of [-3.4, 3.4]) for (let i = 1; i <= 7; i++) for (const s of [-1, 1]) lines.push(x, 37 - i * 1.6, side, x + (s * i * long * 0.225) / 7, 3.6, side * 0.72);
  }
  const bridge = new Group(), cables = new BufferGeometry(); cables.setAttribute("position", new BufferAttribute(new Float32Array(lines), 3));
  const body = new Mesh(deck.done(), m.bridge); body.castShadow = true; bridge.add(body, new LineSegments(cables, m.cable)); bridge.position.set(from[0], 0, from[1]); bridge.rotation.y = -way; group.add(bridge);

  // Boats, and strokes on the water. These are all that moves by itself.
  const hull = new Solid().prism([[-4.6, -1.5], [2.4, -1.5], [5.4, 0], [2.4, 1.5], [-4.6, 1.5]], 0, 1.5).box(-1.6, 0, 3.4, 1.9, 1.5, 3).done();
  const boats = ([[-0.9, 1.28, 0.05, 1.3], [0.2, 1.42, 3.2, 1.7], [-1.35, 0.5, -0.5, 1], [0.85, 1.3, 3.05, 1.2], [-1.5, 0.05, 0.3, 0.9], [-0.35, 1.62, 0.1, 1], ...stages.map(([, , [x, z]]) => [(x + 4) / a, (z - 12) / b, 1.57, 0.95]), ...plan.inlets.map((o) => [o.x / a, o.z / b, o.heading, 0.95])] as [number, number, number, number][]).map(([x, z, heading, size], i) => ({ x: x * a, z: z * b, heading, size, speed: i > 5 ? 0 : 1.1 + 0.5 * chance(`b${i}`) }));
  const fleet = new InstancedMesh(hull, m.far, boats.length); put(fleet);
  const stroke = new PlaneGeometry(1, 1); stroke.rotateX(-Math.PI / 2);
  const strokes = Array.from({ length: 210 }, (_, i) => ({ x: (chance(`r${i}`) - 0.62) * a * 4.4, z: b * (chance(`r${i}`, 1) * 2.4 - 0.5), l: 4 + 9 * chance(`r${i}`, 2), p: chance(`r${i}`, 3) * 6.28 })).filter((s) => !near(s.x, s.z, 1.07) && !(s.x > a && s.z < b * 0.7) && !(s.x < -a * 1.45 && s.z > b * 0.6) && !(s.z < -b * 0.4));
  const ripples = new InstancedMesh(stroke, m.ripple, strokes.length); put(ripples, false, false);
  fleet.frustumCulled = ripples.frustumCulled = far.frustumCulled = ball.frustumCulled = false;

  const place = new Vector3(), size = new Vector3();
  const move = (t: number) => {
    boats.forEach((o, i) => { const s = o.speed ? ((t * o.speed + 60) % 120) - 60 : 0, bob = Math.sin(t * 0.9 + i) * 0.12; fleet.setMatrixAt(i, at.compose(place.set(o.x + Math.cos(o.heading) * s, -3.3 + bob, o.z + Math.sin(o.heading) * s), turn.setFromAxisAngle(UP, -o.heading), size.setScalar(o.size))); });
    strokes.forEach((s, i) => { const k = 0.55 + 0.45 * Math.sin(t * 0.7 + s.p); ripples.setMatrixAt(i, at.compose(place.set(s.x + 3 * Math.sin(t * 0.13 + s.p), -3.12, s.z), turn.identity(), size.set(s.l * k, 1, 0.42))); });
    fleet.instanceMatrix.needsUpdate = ripples.instanceMatrix.needsUpdate = true;
  };
  move(0);
  const colour = (l: Look) => {
    for (const [k, c] of [["water", l.water], ["land", l.land], ["street", l.street], ["pave", l.pave], ["hill", l.hill], ["far", l.far], ["tree", l.tree], ["bridge", l.bridge], ["ripple", l.ripple], ["lawn", l.lawn], ["cable", l.bridge]] as const) (m[k] as { color: Color }).color.set(c);
  };
  return { group, move, colour };
}
