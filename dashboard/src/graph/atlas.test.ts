import { describe, expect, it } from "vitest";
import { boundsOf, harbours, layoutNotes, relief } from "./atlas";

const input = { n: 30, links: [[0, 1], [1, 2], [10, 11], [2, 12], [20, 21]] as [number, number][], group: Array.from({ length: 30 }, (_, i) => Math.floor(i / 10)), groups: 3, aspect: 1 };

describe("layoutNotes", () => {
  it("is deterministic and keeps each territory together", () => {
    const xy = layoutNotes(input);
    expect([...layoutNotes(input)]).toEqual([...xy]);
    const centre = (g: number) => { let x = 0, y = 0; for (let i = g * 10; i < g * 10 + 10; i++) { x += xy[2 * i] / 10; y += xy[2 * i + 1] / 10; } return [x, y]; };
    for (let i = 0; i < 30; i++) {
      const d = [0, 1, 2].map((g) => Math.hypot(xy[2 * i] - centre(g)[0], xy[2 * i + 1] - centre(g)[1]));
      expect(d.indexOf(Math.min(...d))).toBe(input.group[i]);
    }
  });

  it("hardly moves known notes when one is added", () => {
    const before = layoutNotes(input);
    const after = layoutNotes({ ...input, n: 31, group: [...input.group, 1], seed: [...before, NaN, NaN] });
    for (let i = 0; i < 30; i++) expect(Math.hypot(after[2 * i] - before[2 * i], after[2 * i + 1] - before[2 * i + 1])).toBeLessThan(40);
  });
});

it("draws closed contours that shrink with height", () => {
  const { levels } = relief([0, 0, 10, 0, 0, 10], [1, 1, 1], [0.2, 1.5]);
  expect(levels.map((l) => l.length)).toEqual([1, 1]);
  const size = (r: Float32Array) => { const b = boundsOf(r); return b.x1 - b.x0; };
  expect(size(levels[1][0])).toBeLessThan(size(levels[0][0]));
  const r = levels[0][0];
  expect(Math.hypot(r[0] - r[r.length - 2], r[1] - r[r.length - 1])).toBeLessThan(10);
});

it("puts every harbour outside the land", () => {
  const land = { x0: -100, y0: -60, x1: 100, y1: 60 };
  for (const p of harbours(land, 12)) expect(Math.abs(p.x) > 100 || Math.abs(p.y) > 60 || (p.x / 100) ** 2 + (p.y / 60) ** 2 > 1).toBe(true);
});
