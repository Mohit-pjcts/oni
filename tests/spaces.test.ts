// Windows on other Spaces (desktops, full-screen apps included): an agent can work in them, minimised or hidden ones stay out.
// Offline: a fake driver whose window list mimics what Cua's list_windows reports (measured live, Cua 0.32).
import { expect, test } from "bun:test";
import { isWorkable, type Driver, type WindowRaw } from "../src/contracts.ts";
import { windowsOf } from "../src/apps.ts";

const win = (title: string, id: number, over: Partial<WindowRaw> = {}): WindowRaw => ({
  app_name: "Brave Browser", title, pid: 7, window_id: id, bounds: { x: 0, y: 39, width: 1800, height: 1130 },
  is_on_screen: true, on_current_space: true, space_ids: [355], ...over,
});
const onAnotherSpace = (over: Partial<WindowRaw> = {}): Partial<WindowRaw> => ({ is_on_screen: false, on_current_space: false, space_ids: [488], ...over });
const minimised: Partial<WindowRaw> = { is_on_screen: false, on_current_space: null, space_ids: null };
const driverOf = (windows: WindowRaw[]) => ({ listWindows: async () => ({ windows }) }) as unknown as Driver;

test("isWorkable: on screen, or on another Space; a minimised or hidden window (on no Space) is not", () => {
  expect(isWorkable(win("here", 1))).toBe(true);
  expect(isWorkable(win("full-screen elsewhere", 2, onAnotherSpace()))).toBe(true);
  expect(isWorkable(win("minimised", 3, minimised))).toBe(false);
  expect(isWorkable(win("hidden app", 4, { is_on_screen: false, on_current_space: true, space_ids: [355] }))).toBe(false);
  expect(isWorkable({})).toBe(true); // a driver that reports none of these fields (a Windows driver): nothing is excluded
});

test("windowsOf finds an app's window on another Space, and prefers this desktop's when it has one too", async () => {
  expect((await windowsOf(driverOf([win("Moodle", 10, onAnotherSpace())]), "Brave Browser")).map((w) => w.windowId)).toEqual([10]);
  // a smaller window here still comes before a bigger one elsewhere
  const both = [win("Elsewhere", 10, onAnotherSpace()), win("Here", 11, { bounds: { x: 0, y: 39, width: 900, height: 700 } })];
  expect((await windowsOf(driverOf(both), "Brave Browser")).map((w) => w.windowId)).toEqual([11, 10]);
});

test("windowsOf leaves out minimised windows and the thin strips apps keep on other Spaces", async () => {
  const ws = [
    win("Minimised", 20, minimised),
    win("", 21, onAnotherSpace({ bounds: { x: 0, y: 0, width: 1800, height: 39 } })), // menu-bar strip
    win("Real", 22, onAnotherSpace()),
  ];
  expect((await windowsOf(driverOf(ws), "Brave Browser")).map((w) => w.windowId)).toEqual([22]);
});
