// A message Oni hands over: to whom and what are given, never read out of a sentence (live, 24 Dec 2026: "I'm coming" was not sent
// four times: the empty box's prompt was taken for a draft, and the last message received for the name of the person).
import { expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { compilePlan, explicitText, goalValues } from "../src/compile.ts";
import type { ActionResult, Brain, Driver, Helper, Observation, Task, WindowRef } from "../src/contracts.ts";
import { fromFastRead } from "../src/driver.ts";
import { RunLogger } from "../src/logger.ts";
import { runTask } from "../src/loop.ts";
import { perceive } from "../src/perceive.ts";
import type { PilotInput, PilotTurn } from "../src/pilot.ts";
import { parseTasks } from "../src/server.ts";

const OK: ActionResult = { ok: true, channel: "ax", ms: 1, cli: "fake" };
const GOAL = "On instagram.com Messages, signed in as me.example, open the chat with robin (display name 𝖗𝖔𝖇𝖎𝖓, latest message 'Yesssir') and send him exactly this message once: I'm coming. Report in one line whether it shows as sent.";

/** Instagram's page as the native helper reads it in Brave: the box has no name, only a prompt */
class Chats implements Driver {
  readonly win: WindowRef = { pid: 1, windowId: 1, app: "Brave Browser", title: "Instagram • Messages" };
  open = ""; box = ""; sent: [string, string][] = []; typed: string[] = [];
  constructor(open = "") { this.open = open; }
  async observe(agent: string, w: WindowRef): Promise<Observation> {
    const f = (x: number, y: number): [number, number, number, number] => [x, y, 100, 17];
    const row = (t: string, y: number) => ({ r: "AXCheckBox", d: 2, p: 1, t, v: "0", f: f(106, y), a: ["AXPress"] });
    const r = { snap: 1, truncated: false, ms: 1, elements: [
      { r: "AXWindow", d: 0, t: this.win.title, f: [0, 39, 1800, 1130], a: [] },
      { r: "AXWebArea", d: 1, p: 0, t: this.win.title, f: [41, 80, 1759, 1089], a: [] },
      row("𝖗𝖔𝖇𝖎𝖓 Yesssir 5 minutes ago", 348), row("Kim see you 1 hour ago", 420),
      ...(this.open ? [
        { r: "AXHeading", d: 3, p: 1, t: this.open, v: "2", f: f(531, 100), a: [] },
        ...this.sent.map(([, v], i) => ({ r: "AXStaticText", d: 2, p: 1, v, f: f(1500, 500 + i * 30), a: [], x: true })),
        { r: "AXTextArea", d: 2, p: 1, h: "Message...", ...(this.box ? { v: this.box } : {}), f: f(525, 1126), a: ["AXPress"] },
        ...(this.box ? [{ r: "AXButton", d: 2, p: 1, t: "Send", f: f(1700, 1126), a: ["AXPress"] }] : []),
      ] : []),
    ] };
    return { agent, window: w, truncated: false, ms: 1, ...fromFastRead(r as any) };
  }
  private async named(t: string) { return (await this.observe("x", this.win)).elements.find((e) => e.token === t)?.label ?? ""; }
  async click(_a: string, _w: WindowRef, t: string) {
    const l = await this.named(t);
    if (l === "Send") { this.sent.push([this.open, this.box]); this.box = ""; } else if (/ago$/.test(l)) this.open = l.split(" ")[0]!;
    return OK;
  }
  async typeText(_a: string, _w: WindowRef, _t: string, text: string) { this.typed.push(text); this.box += text; return OK; }
  async setValue(_a: string, _w: WindowRef, _t: string, v: string) { this.box = v; return OK; }
  async pressKey() { return OK; }
  async confirm() { return OK; }
  async scroll() { return OK; }
  async ensureSession() {} async endSession() {} async listApps() { return []; } async listWindows() { return { windows: [] }; } async launchApp() { return { pid: 1 }; }
}
/** a pilot that types whatever it is told to, into the box if there is one, else opens the first chat */
const run = async (d: Chats, says: string, message?: Task["message"]) => {
  const asked: string[] = [];
  const pilot = async (i: PilotInput): Promise<PilotTurn> => {
    asked.push(i.goal);
    const at = (re: RegExp) => Number(i.outline.split("\n").find((l) => re.test(l))?.match(/^\[(\d+)\]/)?.[1]);
    const box = at(/text area/), base = { answer: "", evidence: "", costUsd: 0, ms: 0, model: "fake" };
    if (d.sent.length) return { ...base, status: "done", steps: [], answer: "sent" };
    return { ...base, status: "continue", steps: box ? [{ do: "type", ref: box, text: says }] : [{ do: "click", ref: at(/𝖗𝖔𝖇𝖎𝖓/) }] };
  };
  const helper = { canEscalate: true, async plan() { return { steps: [], costUsd: 0, ms: 0, source: "none" }; }, async writeText() { return { text: says, costUsd: 0, ms: 0 }; },
    async verify() { return { achieved: false, answer: "", reason: "", costUsd: 0, ms: 0 }; }, pilot } as unknown as Helper;
  const task: Task = { id: "t1", agent: "Mint-3", app: "Brave Browser", goal: GOAL, message, brain: "oni", status: "queued", steps: 0, seconds: 0, cost: { decisionsUsd: 0, helperUsd: 0 },
    counts: { decisions: 0, actions: 0, helperCalls: 0, gated: 0, foreground: 0, scripted: 0 }, decideMs: [], llmCalls: [] };
  const brain: Brain = { kind: "oni", async classify() { throw new Error("not asked"); } };
  await runTask({ runId: "test", driver: d, brain, helper, signal: new AbortController().signal, win: d.win, sleep: async () => {}, maxSteps: 30,
    log: new RunLogger("t-" + Math.random().toString(36).slice(2), mkdtempSync(join(tmpdir(), "runs-"))) }, task);
  return { task, asked };
};

test("a box that has only a prompt is empty and is called by the prompt, also once something is in it", async () => {
  const d = new Chats("𝖗𝖔𝖇𝖎𝖓");
  const box = async () => perceive(await d.observe("x", d.win), "").items.find((i) => i.role === "AXTextArea")!;
  expect([(await box()).text, (await box()).state, (await box()).value]).toEqual(["Message...", "empty", ""]);
  d.box = "I'm coming";
  expect([(await box()).text, (await box()).state, (await box()).value]).toEqual(["Message...", "filled", "I'm coming"]);
});

test("the message goes to the one it is for, in its exact words and once, whatever the model wants to type", async () => {
  const d = new Chats();
  const { task, asked } = await run(d, "Yesssir", { to: "robin", text: "I'm coming" });
  expect(d.sent).toEqual([["𝖗𝖔𝖇𝖎𝖓", "I'm coming"]]);
  expect([task.status, task.answer]).toEqual(["done", `sent to robin: "I'm coming"`]);
  expect(asked[0]).toContain("I'm coming");
  expect(asked).toHaveLength(2); // open the chat, type: that it was sent is seen in code
});

test("nothing is typed while somebody else's chat is open, nor added to a draft of the user's", async () => {
  const kim = new Chats("Kim");
  expect((await run(kim, "I'm coming", { to: "robin", text: "I'm coming" })).task.status).toBe("failed");
  expect([kim.typed, kim.sent]).toEqual([[], []]);
  const draft = new Chats("𝖗𝖔𝖇𝖎𝖓"); draft.box = "half a thought";
  expect((await run(draft, "I'm coming", { to: "robin", text: "I'm coming" })).task.status).toBe("failed");
  expect([draft.box, draft.sent]).toEqual(["half a thought", []]);
});

test("what a goal says about the screen is neither the text nor the person", () => {
  expect(explicitText(GOAL)).not.toBe("Yesssir");
  expect(goalValues(GOAL).targets).toEqual([]);
  const box = { i: 1, id: "x", text: "Message...", role: "AXTextArea", state: "empty", value: "" } as any;
  const g = "in the open Instagram chat with robin, first click inside the empty message box, then type I'm coming and press Return. 'Message...' is only the placeholder.";
  expect([explicitText(g), compilePlan("Brave Browser", g, [box])]).toEqual([null, null]);
  expect(goalValues("in the Instagram chat with robin, send the message I'm coming exactly once").targets).toEqual([]);
  // text that is handed over stays as it is
  expect(explicitText("create a note that says: call Mum (the last number)")).toBe("call Mum (the last number)");
  expect(goalValues("message Sohan \"hi\"").targets).toEqual(["Sohan"]);
});

test("a task's message has both who and what, or the task is refused", () => {
  const task = (message: unknown) => parseTasks([{ app: "Brave Browser", goal: "g", message }]);
  expect(task({ to: " robin ", text: "I'm coming" })).toEqual({ ok: true, tasks: [{ app: "Brave Browser", goal: "g", message: { to: "robin", text: "I'm coming" } }] });
  for (const bad of [{ to: "robin" }, { text: "hi" }, { to: "", text: "hi" }, "hi"]) expect(task(bad).ok).toBe(false);
});
