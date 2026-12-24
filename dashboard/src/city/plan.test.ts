import { describe, expect, it } from "vitest";
import { area, fillOf, heightOf, within, planCity, type DistrictIn, type NoteIn } from "./plan";

const sizes = [177, 137, 41, 35, 30, 29, 19, 15, 15, 14, 13, 9, 7, 6, 4, 3];
function town(counts = sizes) {
  const notes: NoteIn[] = [], districts: DistrictIn[] = [];
  counts.forEach((n, d) => {
    const own: number[] = [];
    for (let i = 0; i < n; i++) own.push(notes.push({ id: `d${d}/n${i}.md`, degree: (i * 7 + d) % 40, size: 400 + ((i * 997) % 40_000), home: i === 0 }) - 1);
    districts.push({ id: `d${d}`, label: `D${d}`, space: null, notes: own });
  });
  return { notes, districts };
}

describe("the city's plan", () => {
  const { notes, districts } = town(), plan = planCity(notes, districts);
  it("gives every note one building on its own district's ground", () => {
    expect(plan.buildings.map((b) => b.note).sort((a, b) => a - b)).toEqual(notes.map((_, i) => i));
    const of = new Map(districts.flatMap((d, k) => d.notes.map((n) => [n, k] as const)));
    for (const b of plan.buildings) expect(within(plan.districts[of.get(b.note)!].ground, b.x, b.z)).toBe(true);
  });
  it("lets no two buildings stand in each other", () => {
    for (const [i, a] of plan.buildings.entries()) for (const b of plan.buildings.slice(i + 1)) if (Math.abs(a.x - b.x) < 9 && Math.abs(a.z - b.z) < 9) expect(Math.hypot(a.x - b.x, a.z - b.z)).toBeGreaterThan(Math.max(a.w, a.d, b.w, b.d) * 0.98);
  });
  it("keeps the middle free for downtown", () => {
    expect(within(plan.downtown, 0, 0)).toBe(true);
    expect(area(plan.downtown)).toBeGreaterThan(8_000);
    for (const b of plan.buildings) expect(within(plan.downtown, b.x, b.z)).toBe(false);
  });
  it("opens the coast into two inlets that no building stands in", () => {
    expect(plan.inlets).toHaveLength(2);
    for (const i of plan.inlets) expect(within(plan.outline, i.x, i.z)).toBe(false);
    for (const b of plan.buildings) expect(within(plan.outline, b.x, b.z)).toBe(true);
  });
  it("is the same city every time", () => { expect(planCity(notes, districts).buildings).toEqual(plan.buildings); });
  it("leaves every note where it was when notes come and go", () => {
    const at = (p: ReturnType<typeof planCity>, ids: NoteIn[]) => new Map(p.buildings.map((b) => [ids[b.note].id, [b.x, b.z].join()]));
    const was = at(plan, notes), more = town(sizes.map((n, i) => (i === 2 ? n + 4 : i === 3 ? n - 5 : n)));
    more.notes.forEach((n) => { n.degree = (n.degree * 3) % 50; });  // links change too, and with them who is tall
    const now = at(planCity(more.notes, more.districts, plan.memory), more.notes);
    for (const [id, p] of now) if (was.has(id)) expect(p).toBe(was.get(id));
    expect(new Set(now.values()).size).toBe(more.notes.length);
  });
  it("finds a plot for all when a district outgrows its room", () => {
    const more = town(sizes.map((n, i) => (i === 5 ? n * 2 : n))), p = planCity(more.notes, more.districts, plan.memory);
    expect(new Set(p.buildings.map((b) => `${b.x},${b.z}`)).size).toBe(more.notes.length);
  });
  it("stands up to one tiny district, or none", () => {
    const one = town([1]);
    expect(planCity(one.notes, one.districts).buildings).toHaveLength(1);
    expect(planCity([], []).buildings).toEqual([]);
  });
  it("makes more links taller and longer notes fuller", () => {
    expect([0, 6, 18, 185].map(heightOf).map(Math.round)).toEqual([3, 8, 12, 28]);
    expect(fillOf(1_300)).toBeLessThan(fillOf(5_500)); expect(fillOf(60_000)).toBe(1);
  });
});
