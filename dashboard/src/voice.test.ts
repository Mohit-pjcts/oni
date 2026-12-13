import { describe, expect, it } from "vitest";
import { LOW_CREDITS_NOTE, shouldWarn } from "./voice";

describe("voice credit notice", () => {
  it("warns once, only when low", () => {
    expect(shouldWarn({ credits_left: 9000, floor: 3000, low: false }, false)).toBe(false);
    expect(shouldWarn({ credits_left: 2000, floor: 3000, low: true }, false)).toBe(true);
    expect(shouldWarn({ credits_left: 1900, floor: 3000, low: true }, true)).toBe(false);
  });
  it("tells the agent the note is a system message and to be brief", () => {
    expect(LOW_CREDITS_NOTE).toMatch(/not from Mohit/);
    expect(LOW_CREDITS_NOTE).toMatch(/one short sentence/);
  });
});
