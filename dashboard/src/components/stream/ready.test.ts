import { afterAll, beforeEach, expect, it, vi } from "vitest";
import { streamApi } from "@/lib/stream";
import { getReady, sent } from "./ready";

const warm = vi.spyOn(streamApi, "warm");
vi.useFakeTimers();  // one clock for all tests, because what was asked last is remembered
beforeEach(() => { sent(); vi.advanceTimersByTime(3_600_000); warm.mockReset().mockResolvedValue({ warm: true }); });
afterAll(() => { vi.useRealTimers(); });

it("asks when the box gets the focus, then at most once a second, always with the latest words", () => {
  getReady("none", "");
  for (const words of ["w", "wh", "where is", "where is the kite"]) { getReady("none", words); vi.advanceTimersByTime(200); }
  expect(warm.mock.calls).toEqual([["none", ""]]);
  vi.advanceTimersByTime(1000);
  expect(warm.mock.calls).toEqual([["none", ""], ["none", "where is the kite"]]);
});

it("asks once for a chosen Space while you write, and again for the message after that", () => {
  for (let i = 0; i < 5; i++) { getReady("Kites", null); vi.advanceTimersByTime(2000); }
  expect(warm).toHaveBeenCalledTimes(1);
  sent();
  getReady("Kites", null);
  expect(warm).toHaveBeenCalledTimes(2);
  vi.advanceTimersByTime(5 * 60_000);
  getReady("Kites", null);
  expect(warm).toHaveBeenCalledTimes(3);
});

it("says nothing more about a message that was sent, and tries again after a failure", async () => {
  getReady("none", "a");
  getReady("none", "ab");
  sent();
  vi.advanceTimersByTime(5000);
  expect(warm).toHaveBeenCalledTimes(1);
  warm.mockRejectedValueOnce(new Error("offline"));
  getReady("none", "c");
  await vi.advanceTimersByTimeAsync(2000);
  getReady("none", "c");
  expect(warm).toHaveBeenCalledTimes(3);
});
