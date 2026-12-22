import { expect, it } from "vitest";
import { Pace } from "./pace";

it("stops flying on a computer that cannot draw it, and tries again after a minute", () => {
  const pace = new Pace();
  expect(pace.tooSlow([120, 130, 110], 1000)).toBe(false);  // too early to tell
  expect(pace.tooSlow([120, 130, 110, 140], 1000)).toBe(true);
  expect(pace.canFly(1001)).toBe(false);
  expect(pace.canFly(61_000)).toBe(true);
});

it("does not mind one long frame", () => {
  const pace = new Pace();
  expect(pace.tooSlow([400, 16, 17, 16, 16], 1000)).toBe(false);
  expect(pace.canFly(1000)).toBe(true);
});
