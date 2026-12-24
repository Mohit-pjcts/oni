// What moves by itself in the city: cars, the train, ferries and boats, and the light on the water. It means nothing, so it keeps to
// scenery's rules: no names and nothing magenta. It stands where it was while the city rests or Oni works.
import { BufferAttribute, BufferGeometry, Color, Group, InstancedMesh, Matrix4, MeshBasicMaterial, PlaneGeometry, Quaternion, Vector3, type Material } from "three";
import type { Look } from "./colours";
import { material } from "./look";
import { chance, within, type CityPlan } from "./plan";
import { carAt, ferries, streets, type Rails } from "./routes";
import { Solid } from "./shapes";

export interface Life { group: Group; move: (t: number) => void; colour: (l: Look) => void }
const UP = new Vector3(0, 1, 0);

export function life(plan: CityPlan, rail: Rails | null): Life {
  const group = new Group(), [a, b] = plan.half, m = { car: material("plain"), train: material("plain"), deck: material("plain"), boat: material("plain"), ripple: material("plain") };
  const glow = () => new MeshBasicMaterial({ toneMapped: false }), front = glow(), rear = glow(), pane = glow(), lamp = glow(), foam = new MeshBasicMaterial({ side: 2, vertexColors: true, transparent: true, depthWrite: false, toneMapped: false });
  const pose = new Matrix4(), turn = new Quaternion(), at = new Vector3(), size = new Vector3(), tone = new Color();
  const many = (g: BufferGeometry, mat: Material, n: number, casts = false) => { const o = new InstancedMesh(g, mat, n); o.frustumCulled = false; o.castShadow = casts; o.receiveShadow = casts; group.add(o); return o; };
  const put = (all: InstancedMesh[], i: number, x: number, y: number, z: number, heading: number, sx = 1, sy = sx, sz = sx) => { pose.compose(at.set(x, y, z), turn.setFromAxisAngle(UP, -heading), size.set(sx, sy, sz)); for (const o of all) o.setMatrixAt(i, pose); };
  const box = (...a: Parameters<Solid["box"]>) => new Solid().box(...a);

  // Cars: a body, and lights that are white ahead and dim red behind.
  const roads = streets(plan), cars = roads.reduce((n, s) => n + s.cars, 0);
  const ray = new BufferGeometry(); ray.setAttribute("position", new BufferAttribute(new Float32Array([1.5, 0.12, -0.6, 1.5, 0.12, 0.6, 7, 0.12, 1.5, 1.5, 0.12, -0.6, 7, 0.12, 1.5, 7, 0.12, -1.5]), 3));
  ray.setAttribute("color", new BufferAttribute(new Float32Array([1, 1, 1, 0.5, 1, 1, 1, 0.5, 1, 1, 1, 0, 1, 1, 1, 0.5, 1, 1, 1, 0, 1, 1, 1, 0]), 4));
  const beam = new MeshBasicMaterial({ color: "#fff0d0", side: 2, vertexColors: true, transparent: true, depthWrite: false, toneMapped: false }), rays = many(ray, beam, cars);
  const car = [many(box(0, 0, 3, 1.35, 0.1, 0.8).box(-0.15, 0, 1.6, 1.15, 0.8, 1.35).done(), m.car, cars), many(box(1.4, 0, 0.5, 1.4, 0.25, 0.85).done(), front, cars), many(box(-1.4, 0, 0.5, 1.4, 0.25, 0.85).done(), rear, cars), rays];
  for (let i = 0; i < cars; i++) { const k = chance(`car${i}`); car[0].setColorAt(i, tone.setScalar(k < 0.25 ? 2.3 : k < 0.5 ? 1.5 : 1)); }

  // The train: five carriages with a strip of windows, a viaduct over the avenues, and two stations.
  const CAR = 5.2, coach = rail ? [many(box(0, 0, CAR - 0.35, 1.9, 0.35, 2.5).box(0, 0, CAR - 0.7, 1.5, 2.5, 2.75).done(), m.train, 5), many(box(0, 0, CAR - 1, 1.98, 1.25, 2).done(), pane, 5)] : [];
  if (rail) {
    const [from, to] = rail.deck, n = Math.ceil((to - from) / 2), slabs = many(box(0, 0, 2.5, 2.3, -0.5, 0).done(), m.deck, n, true), legs = many(box(0, 0, 0.7, 0.7, 0, 1).done(), m.deck, Math.ceil(n / 7), true);
    for (let i = 0; i < n; i++) { const { at: p, heading } = rail.way.pose(from + i * 2, 2); put([slabs], i, p[0], p[1], p[2], heading); if (i % 7 === 0) put([legs], i / 7, p[0], 0, p[2], heading, 1, p[1] - 0.4, 1); }
    const walk = many(box(0, 1.95, 2.3, 1.5, 0, 0.35).done(), m.deck, 28, true), roof = many(box(0, 1.95, 2.3, 1.7, 3.1, 3.3).box(0, 2.3, 0.25, 0.25, 0.3, 3.1).done(), m.deck, 20, true);
    rail.stations.forEach((s, k) => { for (let i = 0; i < 14; i++) { const { at: p, heading } = rail.way.pose(s + (i - 6.5) * 2, 2); put([walk], k * 14 + i, p[0], p[1], p[2], heading); if (i > 1 && i < 12) put([roof], k * 10 + i - 2, p[0], p[1], p[2], heading); } });
  }

  // Two ferries with a wake, and smaller boats on long loops; those at the landing stages and in the inlets are moored.
  const sail = ferries(plan), wake = new BufferGeometry(), W = 15;
  wake.setAttribute("position", new BufferAttribute(new Float32Array([0, 0, -1.2, 0, 0, 1.2, -W, 0, 3.4, 0, 0, -1.2, -W, 0, 3.4, -W, 0, -3.4]), 3)); wake.setAttribute("normal", new BufferAttribute(new Float32Array(Array.from({ length: 18 }, (_, i) => (i % 3 === 1 ? 1 : 0))), 3));
  wake.setAttribute("color", new BufferAttribute(new Float32Array([1, 1, 1, 0.5, 1, 1, 1, 0.5, 1, 1, 1, 0, 1, 1, 1, 0.5, 1, 1, 1, 0, 1, 1, 1, 0]), 4));
  const hull = (l: number, w: number, h: number) => new Solid().prism([[-l / 2, -w * 0.32], [-l * 0.38, -w / 2], [l * 0.32, -w / 2], [l / 2, 0], [l * 0.32, w / 2], [-l * 0.38, w / 2], [-l / 2, w * 0.32]], 0, h);
  const ferry = [many(hull(14, 4.4, 1.5).box(-0.6, 0, 10, 3.6, 1.5, 3.3).box(-0.8, 0, 6.4, 2.8, 3.3, 4.7).box(-2.2, 0, 1.1, 1.1, 4.7, 6).done(), m.boat, 2), many(box(-0.6, 0, 9.2, 3.7, 2.1, 2.8).box(-0.8, 0, 5.8, 2.9, 3.7, 4.3).done(), pane, 2)];
  const small = ([[-1.32, 1.02, 0.6, 1.2, 1], [0.24, 1.72, 3.2, 1.5, 1], [-1.4, 0.35, -1.2, 1, 1], [0.98, 1.36, 2.7, 1.1, 1], [-1.55, -0.05, 0.3, 0.9, 1], [-0.75, 1.72, 0.1, 1.1, 1], ...plan.inlets.map((o) => [o.x / a, o.z / b, o.heading, 0.95, 0])] as [number, number, number, number, number][]).map(([x, z, heading, k, goes], i) => ({ x: x * a, z: z * b, heading, k, goes, speed: 2.6 + 1.3 * chance(`b${i}`), from: 6.28 * chance(`b${i}`, 1) }));
  const boats = [many(hull(9, 3, 1.4).box(-1.4, 0, 3.4, 1.9, 1.4, 2.9).done(), m.boat, small.length), many(box(-1.4, 0, 2.8, 2, 1.9, 2.5).done(), lamp, small.length)], wakes = many(wake, foam, 2 + small.length); wakes.renderOrder = 1;
  const stroke = new PlaneGeometry(1, 1); stroke.rotateX(-Math.PI / 2);
  const near = (x: number, z: number) => within(plan.outline, x / 1.07, z / 1.07), strokes = Array.from({ length: 210 }, (_, i) => ({ x: (chance(`r${i}`) - 0.62) * a * 4.4, z: b * (chance(`r${i}`, 1) * 2.4 - 0.5), l: 4 + 9 * chance(`r${i}`, 2), p: chance(`r${i}`, 3) * 6.28 })).filter((s) => !near(s.x, s.z) && !(s.x > a && s.z < b * 0.7) && !(s.x < -a * 1.45 && s.z > b * 0.6) && !(s.z < -b * 0.4));
  const ripples = many(stroke, m.ripple, strokes.length);

  const move = (t: number) => {
    let i = 0; for (const s of roads) for (let c = 0; c < s.cars; c++) { const { at: p, heading } = s.way.pose(carAt(s, c, t), 2.4); put(car, i++, p[0], p[1], p[2], heading); }
    if (rail) { const { s } = rail.table.at(rail.start + t); for (let c = 0; c < 5; c++) { const { at: p, heading } = rail.way.pose(s + (2 - c) * CAR, 3.4); put(coach, c, p[0], p[1], p[2], heading); } }
    for (let k = 0; k < 2; k++) { const { s, speed } = sail.table.at(t + 26 + (k * sail.table.period) / 2), { at: p, heading } = sail.way.pose(s, 9); put(ferry, k, p[0], p[1] + 0.08 * Math.sin(t * 0.9 + k * 2), p[2], heading); put([wakes], k, p[0] - Math.cos(heading) * 5.5, -3.14, p[2] - Math.sin(heading) * 5.5, heading, 0.01 + speed / 6, 1, 1); }
    small.forEach((o, k) => {
      const R = 34, g = o.from + (t * o.speed) / R, u = o.goes * R * Math.cos(g), v = o.goes * 11 * Math.sin(g), c = Math.cos(o.heading), n = Math.sin(o.heading), way = o.goes ? o.heading + Math.atan2(11 * Math.cos(g), -R * Math.sin(g)) : o.heading;
      const x = o.x + u * c - v * n, z = o.z + u * n + v * c; put(boats, k, x, -3.3 + 0.12 * Math.sin(t * 0.9 + k), z, way, o.k); put([wakes], 2 + k, x - Math.cos(way) * 3.4 * o.k, -3.14, z - Math.sin(way) * 3.4 * o.k, way, 0.01 + 0.55 * o.goes, 1, 0.5);
    });
    strokes.forEach((s, k) => put([ripples], k, s.x + 5 * Math.sin(t * 0.2 + s.p), -3.12, s.z, 0, s.l * (0.55 + 0.45 * Math.sin(t * 1.1 + s.p)), 1, 0.42));
    for (const o of [...car, ...coach, ...ferry, ...boats, wakes, ripples]) o.instanceMatrix.needsUpdate = true;
  };
  move(0);
  const colour = (l: Look) => {
    m.car.color.set(l.car); m.train.color.set(l.train); m.deck.color.set(l.dark ? l.house2 : l.far); m.boat.color.set(l.dark ? l.house : l.tower); m.ripple.color.set(l.ripple);
    rays.visible = l.dark; front.color.set(l.dark ? "#fff3da" : l.car); rear.color.set(l.tail); pane.color.set(l.pane); lamp.color.set(l.pane); foam.color.set(l.dark ? "#8fa3b2" : "#ffffff");
  };
  return { group, move, colour };
}
