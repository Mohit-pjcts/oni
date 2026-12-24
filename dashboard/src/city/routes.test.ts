import { describe, expect, it } from "vitest";
import { planCity, within, type DistrictIn, type NoteIn } from "./plan";
import { bridgeOf, carAt, ferries, rails, streets } from "./routes";

const notes: NoteIn[] = [], districts: DistrictIn[] = [];
[177, 137, 41, 35, 30, 29, 19, 15, 15, 14, 13, 9, 7, 6, 4, 3].forEach((n, d) => { const own: number[] = []; for (let i = 0; i < n; i++) own.push(notes.push({ id: `d${d}/n${i}.md`, degree: (i * 7 + d) % 40, size: 4000, home: i === 0 }) - 1); districts.push({ id: `d${d}`, label: `D${d}`, space: null, notes: own }); });
const plan = planCity(notes, districts);

describe("the city's traffic", () => {
  const roads = streets(plan);
  it("keeps cars on the avenues, off the pavements and out of the water", () => {
    expect(roads.reduce((n, s) => n + s.cars, 0)).toBeGreaterThan(80); expect(roads.reduce((n, s) => n + s.cars, 0)).toBeLessThanOrEqual(134);
    for (const s of [roads[0], ...roads.slice(3)]) for (const [x, , z] of s.way.at) { expect(within(plan.quay, x, z)).toBe(true); for (const d of plan.districts) for (const b of d.blocks) expect(within(b, x, z)).toBe(false); }
  });
  it("lets no car reverse or run into the one ahead", () => {
    for (const s of roads) for (let t = 0; t < 40; t += 0.25) for (let i = 0; i < s.cars; i++) { const at = carAt(s, i, t), next = i + 1 < s.cars ? carAt(s, i + 1, t) : carAt(s, 0, t) + s.way.long; expect(next - at).toBeGreaterThan(3.3); expect(carAt(s, i, t + 0.25)).toBeGreaterThanOrEqual(at - 1e-6); }
  });
  it("runs the train between the houses, and smoothly", () => {
    const { way, table, stations, start, deck } = rails(plan)!;
    let close = Infinity; for (let i = deck[0]; i < deck[1]; i++) { const [x, , z] = way.at[i]; for (const b of plan.buildings) close = Math.min(close, Math.hypot(b.x - x, b.z - z) - Math.max(b.w, b.d) / 2); }
    expect(close).toBeGreaterThan(0.9);
    let was = table.at(0).s; for (let t = 0.1; t < table.period; t += 0.1) { const { s, speed } = table.at(t); expect(speed).toBeLessThan(18.5); const step = (((s - was) % way.long) + way.long) % way.long; expect(step).toBeLessThan(2.2); was = s; }
    for (const s of stations) expect(within(plan.outline, way.at[s][0], way.at[s][2])).toBe(true);
    const [x, , z] = way.point(table.at(start).s); expect(Math.hypot(x - bridgeOf(plan).from[0], z - bridgeOf(plan).from[1])).toBeLessThan(20);  // it starts where the bridge lands
    expect(way.point(table.at(start + 3).s)[0]).toBeGreaterThan(x);  // on its way into the city
    let away = 0; for (let t = 0; t < table.period; t += 0.5) { const p = way.point(table.at(t).s); if (!within(plan.quay, p[0], p[2])) away += 0.5; }
    expect(away / table.period).toBeLessThan(0.25);
  });
  it("keeps the ferries in the water", () => { const { way } = ferries(plan); for (const [x, , z] of way.at) expect(within(plan.quay, x, z)).toBe(false); });
});
