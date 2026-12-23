// Windows of Mac apps are read by the native helper, and by Cua when the helper cannot do it well (src/driver.ts, observeApp).
import { expect, test } from "bun:test";
import { CliDriver } from "../src/driver.ts";

const el = (r: string, t: string, p?: number, a = ["AXPress"]) => ({ r, t, a, d: p === undefined ? 0 : 1, ...(p === undefined ? {} : { p }), f: [0, 0, 10, 10] });
const WINDOW = el("AXWindow", "Notes"), BUTTONS = ["close", "zoom", "minimise"].map((n) => el("AXButton", n, 0));
const win = (app = "Notes") => ({ pid: 1, windowId: 2, app, title: app }) as any;
/** a driver whose helper answers with these, one after another (the last one stays) */
function driver(...answers: any[]) {
  const d = new CliDriver() as any, asked = { fast: 0, cua: 0 };
  d.fast = { on: true, read: async () => { asked.fast++; const a = answers.length > 1 ? answers.shift() : answers[0]; return a && { snap: 1, truncated: false, ms: 5, ...a }; } };
  d.observeCua = async (_: string, w: any) => { asked.cua++; d.woken.set(w.pid, Date.now()); return { elements: [], via: "cua" }; };
  return { d, asked };
}

test("an app's window is read by the helper alone; a chat or a save panel always by Cua", async () => {
  const { d, asked } = driver({ elements: [WINDOW, ...BUTTONS, el("AXButton", "New", 0), el("AXButton", "Share", 0)] });
  expect((await d.observe("Mint-3", win())).elements).toHaveLength(6);
  expect(asked).toEqual({ fast: 1, cua: 0 });
  await d.observe("Mint-3", win(), { exact: true });
  await d.observe("Mint-3", win(), { maxDepth: 4 });
  expect(asked).toEqual({ fast: 1, cua: 2 });
});

test("a window with nothing but its own buttons goes to Cua; a plain text document does not", async () => {
  expect((await driver({ elements: [WINDOW, ...BUTTONS] }).d.observe("Mint-3", win())).via).toBe("cua");
  expect((await driver({ elements: [WINDOW, ...BUTTONS, el("AXTextArea", "", 0)] }).d.observe("Mint-3", win())).elements).toHaveLength(5);
  expect((await driver(undefined).d.observe("Mint-3", win())).via).toBe("cua");
});

test("an app that is a web page inside is read by the helper only once Cua has woken it", async () => {
  const { d, asked } = driver({ elements: [WINDOW, ...BUTTONS, el("AXWebArea", "page", 0), el("AXButton", "Send", 4)] });
  await d.observe("Mint-3", win("Claude"));
  await d.observe("Mint-3", win("Claude"));
  expect(asked).toEqual({ fast: 2, cua: 1 });
});

test("a window that takes too long is left to Cua for a while: not for one slow moment, but when it happens again", async () => {
  const { d, asked } = driver({ elements: [WINDOW], truncated: true });
  await d.observe("Mint-3", win());
  expect(d.tooSlow.get(2).until - Date.now()).toBeLessThan(3000);
  await d.observe("Mint-3", win());
  expect(asked).toEqual({ fast: 1, cua: 2 });
  d.tooSlow.set(2, { until: Date.now() - 1 });
  await d.observe("Mint-3", win());
  expect(d.tooSlow.get(2).until - Date.now()).toBeGreaterThan(50_000);
});
