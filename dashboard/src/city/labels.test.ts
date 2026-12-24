import { describe, expect, it } from "vitest";
import { settle, through, type Tag } from "./labels";

const room = { x: 0, y: 0, w: 800, h: 600 }, tag = (key: string, x: number, y: number): Tag => ({ key, x, y, w: 100, h: 24, over: false, gap: 10 });

describe("names in the city", () => {
  it("never overlap, and the first in line is always there", () => {
    const tags = Array.from({ length: 30 }, (_, i) => tag(`t${i}`, 300 + (i % 6) * 30, 250 + Math.floor(i / 6) * 20)), at = settle(tags, [], [], room, new Map());
    expect(at.has("t0")).toBe(true); expect(at.size).toBeLessThan(30);
    const boxes = tags.filter((t) => at.has(t.key)).map((t) => ({ x: t.x + at.get(t.key)!.dx, y: t.y + at.get(t.key)!.dy }));
    for (const [i, a] of boxes.entries()) for (const b of boxes.slice(i + 1)) expect(Math.abs(a.x - b.x) >= 108 || Math.abs(a.y - b.y) >= 32).toBe(true);
  });
  it("keep their spot while it is free", () => {
    const old = new Map([["a", { slot: 5, dx: -50, dy: 10 }]]);
    expect(settle([tag("a", 300, 300)], [], [], room, old).get("a")!.slot).toBe(5);
    expect(settle([tag("a", 300, 300)], [{ x: 250, y: 300, w: 100, h: 40 }], [], room, old).get("a")!.slot).not.toBe(5);
  });
  it("make way for the line to the chat, and stay in the room", () => {
    const at = settle([tag("a", 300, 300)], [], [[300, 300, 300, 0]], room, new Map()).get("a")!;
    expect(through([300, 300, 300, 0], { x: 300 + at.dx, y: 300 + at.dy, w: 100, h: 24 })).toBe(false);
    expect(settle([tag("a", 900, 300)], [], [], room, new Map()).size).toBe(0);
  });
});
