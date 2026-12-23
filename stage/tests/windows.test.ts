// Oni's own browser windows (src/windows.ts): one for each chat, never the user's tabs, closed when the chat is done with it.
import { beforeEach, expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fromThisComputer } from "../src/localonly.ts";
import { Extensions, OniWindows, STAYS } from "../src/windows.ts";

const BRAVE = "Brave Browser", apps = [{ name: BRAVE, bundle_id: "b", running: true }, { name: "Safari", bundle_id: "s", running: true }];
let screen: any[], asked: any[], scripts: string[], now: number, front: boolean, file: string;
const shown = (id: number, app = BRAVE, title = `w${id}`) => ({ window_id: id, pid: 1, app_name: app, title, bounds: { x: 0, y: 0, width: 900, height: 700 }, is_on_screen: true, on_current_space: true, layer: 0 });
const driver = { listWindows: async () => ({ windows: screen }) } as any;

beforeEach(() => { screen = [shown(1)]; asked = []; scripts = []; now = 1000; front = false; file = join(mkdtempSync(join(tmpdir(), "stage-")), "windows.json"); });
function keeper(extension = true) {
  const line = new Extensions();
  const socket = { send(text: string) {
    const m = JSON.parse(text); asked.push(m);
    if (m.do === "open") screen.push(shown(50 + screen.length));
    if (m.do === "close") screen = screen.filter((w) => w.window_id < 50);
    queueMicrotask(() => line.hear(socket, JSON.stringify({ id: m.id, win: 900 })));
  } };
  if (extension) line.hear(socket, '{"hello":["Chromium","Brave"]}');
  const script = async (s: string) => {
    scripts.push(s);
    if (s.includes("make new document")) { screen.push(shown(70, "Safari")); return "70"; }
    return s.includes("get id of window 1") ? "900" : "";
  };
  return new OniWindows(line, file, script, () => now, async () => front);
}

test("a chat's jobs share one window of their own, and another chat gets another", async () => {
  const w = keeper();
  expect(await w.mine(driver, "a", BRAVE)).toBeUndefined();
  const first = await w.open(driver, "a", BRAVE, "https://github.com");
  expect(first.windowId).not.toBe(1);
  expect((await w.open(driver, "a", BRAVE, "https://example.com")).windowId).toBe(first.windowId);
  expect((await w.open(driver, "b", BRAVE, "https://example.com")).windowId).not.toBe(first.windowId);
  expect(asked.map((m) => m.do)).toEqual(["open", "go", "open"]);
  expect(scripts.join()).not.toMatch(/activate|make new window/);
});

test("the window outlives the job and the turn for a while, and is closed after that", async () => {
  const w = keeper();
  await w.open(driver, "a", BRAVE, "https://github.com");
  w.rest("a", BRAVE, { ok: true, keep: false });
  w.done("a");
  now += STAYS.done - 1;
  await w.sweep(driver, apps);
  expect(screen).toHaveLength(2);
  now += 1;
  await keeper().sweep(driver, apps); // Stage may have been restarted: the list is on disk
  expect(screen).toHaveLength(1);
});

test("a window stays while a job runs, while the user looks at it, longer after a failure, and for good if they want the page", async () => {
  const w = keeper();
  await w.open(driver, "a", BRAVE, "https://github.com");
  w.done("a"); now += 60 * STAYS.unknown;
  await w.sweep(driver, apps);
  expect(screen).toHaveLength(2);
  w.rest("a", BRAVE, { ok: false, keep: false });
  w.done("a"); now += STAYS.done + 1;
  await w.sweep(driver, apps);
  expect(screen).toHaveLength(2);
  now += STAYS.failed; front = true;
  await w.sweep(driver, apps);
  expect(screen).toHaveLength(2);
  w.rest("a", BRAVE, { ok: true, keep: true });
  now += 60 * STAYS.unknown; front = false;
  await w.sweep(driver, apps);
  expect(screen).toHaveLength(2);
});

test("Safari gets a window too; Brave without the extension is left alone, because it would come to the front", async () => {
  const w = keeper(false);
  expect((await w.open(driver, "a", "Safari", "https://github.com")).windowId).toBe(70);
  expect(await w.ready(apps[0]!)).toBe(false);
  expect(w.open(driver, "a", BRAVE, "https://github.com")).rejects.toThrow("extension");
  expect(scripts.join()).not.toMatch(/activate|make new window|Brave/);
});

test("addresses are checked, and only the browser extension may come with an extension's origin", async () => {
  expect(keeper().open(driver, "a", BRAVE, "file:///etc/passwd")).rejects.toThrow("refused");
  const from = (origin: string) => new Request("http://127.0.0.1:3000/browser", { headers: { host: "127.0.0.1:3000", origin } });
  expect(fromThisComputer(from("chrome-extension://abc"), true)).toBe(true);
  expect(fromThisComputer(from("chrome-extension://abc"))).toBe(false);
  expect(fromThisComputer(from("https://evil.example"), true)).toBe(false);
});

test("the extension hears when a job begins and ends in a window: a page that lands there in between is the user's", async () => {
  const w = keeper();
  await w.open(driver, "a", BRAVE, "https://github.com");
  await w.open(driver, "a", BRAVE, "https://example.com");
  w.rest("a", BRAVE, { ok: true, keep: false });
  await w.mine(driver, "a", BRAVE); // the next job
  await w.open(driver, "a", BRAVE, "https://example.com");
  expect(asked.map((m) => m.do + (m.fresh ? " fresh" : ""))).toEqual(["open", "go", "rest", "go fresh"]);
});

test("a page a click led to is opened again by its address, and only in Oni's own window", async () => {
  const w = keeper(), own: number[] = [];
  const { windowId } = await w.open({ ...driver, own: (id: number) => own.push(id) } as any, "a", BRAVE, "https://github.com");
  expect(own).toEqual([windowId]);
  expect(await w.wake(windowId)).toBe(true);
  expect(scripts.at(-1)).toContain("URL of active tab");
  expect(await w.wake(1)).toBe(false);
});
