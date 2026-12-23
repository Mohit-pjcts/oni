// "Oni" wakes, "sleep" ends it (src/wake.ts), and a sentence said while a job runs goes on with that job.
import { afterAll, expect, test } from "bun:test";
import { LiveTalk, goesOnWith } from "../src/live.ts";
import { startPanel } from "../src/server.ts";
import { afterName, thenSleep } from "../src/wake.ts";

test("the name is told from words that sound like it", () => {
  expect(afterName("Oni, open YouTube.")).toBe("open YouTube.");
  expect(afterName("Hey, Oni. What's the weather?")).toBe("What's the weather?");
  expect(afterName("Oni.")).toBe("");
  for (const no of ["Only one of them is open.", "Honey, I'm home.", "I told Oni about it", "Open YouTube"]) expect(afterName(no)).toBeUndefined();
  // the Mac's own words cannot spell it: "only" counts when nothing or an order follows
  expect(afterName("Only open YouTube", true)).toBe("open YouTube");
  expect(afterName("Only", true)).toBe("");
  expect(afterName("Only one of them is open", true)).toBeUndefined();
});

test("sleep ends it, alone or after an order, but not inside a sentence", () => {
  for (const yes of ["Sleep.", "Go to sleep", "okay, go to sleep now", "Oni, sleep."]) expect(thenSleep(yes)).toEqual({ text: "", sleep: true });
  expect(thenSleep("Open Safari. Okay, go to sleep.")).toEqual({ text: "Open Safari", sleep: true });
  for (const no of ["how much sleep did I get", "search for sleep music", "look up sleep"]) expect(thenSleep(no).sleep).toBe(false);
});

test("what is said next goes on with the running job", async () => {
  const t = new LiveTalk();
  t.hear("Open YouTube", true); t.markSeen();
  t.reopen();
  expect(t.final).toBe(false);
  t.hear("look up"); t.hear("look up Sidemen.", true);
  expect(t.text).toBe("Open YouTube. look up Sidemen.");
  expect(t.fresh).toBe("look up Sidemen.");
  expect(goesOnWith("look up Sidemen")).toBe(true);
  expect(goesOnWith("no, the other one")).toBe(true);
  expect(goesOnWith("what's on my calendar tomorrow")).toBe(false);
});

const keyBefore = process.env.TYPESAFE_API_KEY;
process.env.TYPESAFE_API_KEY ||= "test"; // a job is refused without one
const jobs: string[] = [];
let onText: (t: string) => void = () => {}, final = "";
const panel = startPanel(0, "tok", {
  driver: { medianClickMs: () => 0, fast: { on: false }, counts: {}, cuaCursors: true, listApps: async () => [], listWindows: async () => ({ windows: [] }) },
  onstage: () => ({ inLesson: false, explained: 0, peekScreenshot: async () => undefined, ask: async () => ({ ok: true, steps: [] }), begin() {}, go() {}, dismiss() {}, discard() {}, say() {} }),
  locked: async () => false,
  ears: (o: any) => { onText = o.onText; return { failed: false, hear() {}, drop() {}, finish: async () => final }; },
  live: async (o: any) => {
    while (!o.talk.final) await o.talk.next(o.signal);
    jobs.push(o.talk.text);
    return { task: { id: "t1", agent: "Mint-3", app: "Notes", goal: o.talk.text, brain: "jev", status: "done", steps: 1, seconds: 1, cost: { decisionsUsd: 0, helperUsd: 0 }, counts: { decisions: 0, actions: 1, helperCalls: 0, gated: 0, foreground: 0, scripted: 0 }, decideMs: [], llmCalls: [] },
      totals: { tasks: 1, done: 1, failed: 0, seconds: 1, decisionsUsd: 0, helperUsd: 0, decisions: 0, actions: 1, medianDecideMs: 0 } };
  },
} as any);
afterAll(() => { panel.stop(true); if (keyBefore === undefined) delete process.env.TYPESAFE_API_KEY; });

test("only what follows the name is done, and a sentence that is not for Oni is dropped", async () => {
  const got: any[] = [], ws = new WebSocket(`ws://127.0.0.1:${panel.port}/overlay?token=tok`);
  ws.onmessage = (e) => { const m = JSON.parse(String(e.data)); if (/^(awake|sleep|notcalled|quit)$/.test(m.type)) got.push(m.type); };
  await new Promise((r) => { ws.onopen = r; });
  const say = async (hands: string, words: string[]) => {
    ws.send(JSON.stringify({ type: "begin", hands })); ws.send(new Uint8Array(3200));
    await Bun.sleep(30);
    for (const w of words) onText(w);
    final = words.at(-1)!;
    ws.send(JSON.stringify({ type: "ask", text: "", spoken: true }));
    await Bun.sleep(150);
  };
  await say("call", ["Only", "Only one of them", "Only one of them is open."]);
  expect(got).toEqual(["notcalled"]);
  await say("call", ["Oni,", "Oni, open Notes."]);
  await say("awake", ["Sleep."]);
  expect(got).toEqual(["notcalled", "awake", "sleep"]);
  expect(jobs).toEqual(["open Notes."]);
  panel.quitOverlays();
  await Bun.sleep(30);
  expect(got.at(-1)).toBe("quit");
  ws.close();
});
