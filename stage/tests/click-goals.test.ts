// Goals that name a control to click (STEPS.md 215): a control that is not in the window fails at once instead of being
// searched for by name, and a goal that only asks for clicks is finished in code when the named control was clicked.
// Both came out of 185 real tasks Oni sent to Backstage (44% finished; Outlook 6 of 38). Offline: a small fake app.
import { expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ActionResult, AxElement, Brain, Decision, Driver, Facts, Helper, Item, Observation, PlanStep, Task, WindowRef } from "../src/contracts.ts";
import { clickGoal, controlNoun, labelInGoal, sendIntent } from "../src/compile.ts";
import { RunLogger } from "../src/logger.ts";
import { runTask } from "../src/loop.ts";

const OK: ActionResult = { ok: true, channel: "ax", ms: 1, cli: "fake" };
const fronted: string[] = [];
const FRONT = { current: async () => "Terminal", bring: async (a: string) => { fronted.push(a); }, restore: async () => {} };
const newTask = (goal: string, app = "Microsoft Outlook"): Task => ({
  id: "t1", agent: "Mint-3", app, goal, brain: "jev", status: "queued", steps: 0, seconds: 0,
  cost: { decisionsUsd: 0, helperUsd: 0 }, counts: { decisions: 0, actions: 0, helperCalls: 0, gated: 0, foreground: 0, scripted: 0 }, decideMs: [], llmCalls: [],
});
const ctxOf = (driver: Driver & { win: WindowRef }, brain: Brain, helper: Helper, maxSteps?: number) => ({
  runId: "test", driver, brain, helper, signal: new AbortController().signal, win: driver.win, sleep: async () => {}, maxSteps, saveDeps: { front: FRONT },
  log: new RunLogger("t-" + Math.random().toString(36).slice(2), mkdtempSync(join(tmpdir(), "runs-"))),
});
const decide = (kind: Decision["kind"], item?: number): Decision =>
  ({ kind, item, kindConf: 1, itemConf: 1, gate: 1, backend: "jev", model: "x", inputTokens: 0, outputTokens: 0, costUsd: 0, ms: 1 });
class Scripted implements Brain {
  readonly kind = "jev" as const; readonly model = "x";
  constructor(private pick: (items: Item[]) => Decision) {}
  async classify(_f: Facts, items: Item[]) { return this.pick(items); }
}
const by = (items: Item[], text: string) => items.find((i) => i.text === text)?.i;
class StubHelper implements Helper {
  canEscalate = false;
  constructor(private steps: PlanStep[] = [], private source = "none", private achieved = false) {}
  async plan() { return { steps: this.steps, costUsd: 0, ms: 0, source: this.source }; }
  async writeText() { return { text: "", costUsd: 0, ms: 0 }; }
  async verify() { return { achieved: this.achieved, answer: this.achieved ? "done" : "", reason: "not shown", costUsd: 0, ms: 0 }; }
}
/** Outlook's inbox: no reply is open, so there is no Attach File button. `onClick` lets a click change the window */
class Inbox implements Driver {
  readonly win: WindowRef = { pid: 1, windowId: 1, app: "Microsoft Outlook", title: "Inbox" };
  clicks: string[] = []; typed: string[] = [];
  els: AxElement[];
  constructor(labels: string[], private onClick: (label: string, els: AxElement[]) => void = () => {}) {
    this.els = [{ index: 0, role: "AXWindow", depth: 0, label: "Inbox", actions: [] },
      ...labels.map((l, i) => ({ index: i + 1, parent: 0, depth: 1, role: "AXButton", label: l, token: `t${i + 1}`, actions: ["AXPress"], frame: { x: 10 * i, y: 10, w: 80, h: 24 } })),
      { index: 90, parent: 0, depth: 1, role: "AXSearchField", label: "Search", token: "t90", actions: [], frame: { x: 0, y: 0, w: 200, h: 20 } }];
  }
  async ensureSession() {} async endSession() {} async listApps() { return []; } async listWindows() { return { windows: [] }; } async launchApp() { return { pid: 1 }; }
  async observe(agent: string, w: WindowRef): Promise<Observation> { return { agent, window: w, truncated: false, ms: 1, elements: this.els.map((e) => ({ ...e })) }; }
  async click(_a: string, _w: WindowRef, t: string) { const label = this.els.find((e) => e.token === t)?.label ?? t; this.clicks.push(label); this.onClick(label, this.els); return OK; }
  async typeText(_a: string, _w: WindowRef, _t: string, text: string) { this.typed.push(text); return OK; }
  async setValue(_a: string, _w: WindowRef, _t: string, v: string) { this.typed.push(v); return OK; }
  async pressKey() { return OK; } async scroll() { return OK; } async confirm() { return OK; }
}

test("controlNoun: a name the goal calls a button, icon, dropdown or menu item is a control; a person or a page is not", () => {
  const g = "click the Attach File button in the toolbar of the open reply, then click the menu item Browse this Mac in the dropdown that opens";
  expect(controlNoun(g, "Attach File")).toBe("button");
  expect(controlNoun(g, "Browse this Mac")).toBe("menu item");
  expect(controlNoun("click the 'Reply' button", "Reply")).toBe("button");
  expect(controlNoun("click the button called 'Zorp Frobnicate' on the page", "Zorp Frobnicate")).toBe("button");
  expect(controlNoun("open the chat with Mum", "Mum")).toBeUndefined();
  expect(controlNoun("click the link 'Announcements' under General", "Announcements")).toBeUndefined();
  expect(controlNoun(g, "reply")).toBeUndefined(); // "the open reply" is a noun phrase, not a control
});

test("clickGoal: only clicks, nothing to see afterwards; labelInGoal: the control the goal names, not a look-alike", () => {
  expect(clickGoal("click the 'Attach File' button in the toolbar of the open reply")).toBe(1);
  expect(clickGoal("click the Attach File button, then click the menu item Browse this Mac in the dropdown that opens")).toBe(2);
  expect(clickGoal("click the Attach File button so a file chooser opens")).toBeUndefined();
  expect(clickGoal("click Reply and tell me what happens")).toBeUndefined();
  expect(clickGoal("click Reply, then type hello")).toBeUndefined();
  const g = "click the Attach File button in the toolbar of the open reply";
  expect(labelInGoal(g, "Attach File, pressed")).toBe(true);
  expect(labelInGoal(g, "Reply")).toBe(false); // the live mistake: Reply was clicked for "the open reply"
  expect(labelInGoal("click the 'Reply' button", "Reply")).toBe(true);
});

test("a control that is not in the window fails at once: nothing is searched for, nothing else is clicked", async () => {
  const app = new Inbox(["My Day", "New Email", "Reply", "Reply all"]);
  const helper = new StubHelper([{ action: "click", target: "Attach File" }], "llm");
  const task = await runTask(ctxOf(app, new Scripted((items) => decide("click", by(items, "Reply"))), helper), newTask("click the 'Attach File' button in the toolbar of the open reply"));
  expect(task.exception?.code).toBe("control_missing");
  expect(task.exception?.reason).toContain("'Attach File'");
  expect(task.exception?.reason).toContain("Reply"); // what it can see, so Oni can work out the state
  expect(app.typed).toEqual([]); // not typed into the mail search box
  expect(app.clicks).toEqual([]); // and no Reply click either
});

test("a control with a slightly different label is not declared missing: it shares a word with something on screen", async () => {
  const app = new Inbox(["My Day", "Attach"]);
  const helper = new StubHelper([{ action: "click", target: "Attach File" }], "llm");
  const task = await runTask(ctxOf(app, new Scripted((items) => decide("click", by(items, "Attach"))), helper, 4), newTask("click the 'Attach File' button in the toolbar"));
  expect(task.exception?.code).not.toBe("control_missing");
});

test("a goal that only clicks a named control is done once it was clicked and the window changed, whatever the verifier says", async () => {
  const app = new Inbox(["New Email", "Attach File"], (label, els) => {
    if (label === "Attach File") els.push({ index: 50, parent: 0, depth: 1, role: "AXMenuItem", label: "Browse this Mac", token: "t50", actions: ["AXPress"], frame: { x: 0, y: 40, w: 120, h: 20 } });
  });
  // a verifier that never approves: the old path failed this task three times in a row
  const task = await runTask(ctxOf(app, new Scripted((items) => decide("click", by(items, "Attach File"))), new StubHelper([], "none", false), 6), newTask("click the 'Attach File' button in the toolbar of the open reply"));
  expect(task.status).toBe("done");
  expect(task.answer).toContain("clicked 'Attach File'");
  expect(app.clicks).toEqual(["Attach File"]); // exactly one click, no second try
});

test("a click on some other control does not finish the goal, and neither does a click that changed nothing", async () => {
  const other = new Inbox(["New Email", "Reply", "Attach File"], (label, els) => { if (label === "Reply") els.push({ index: 60, parent: 0, depth: 1, role: "AXButton", label: "Send", token: "t60", actions: ["AXPress"], frame: { x: 0, y: 0, w: 40, h: 20 } }); });
  const t1 = await runTask(ctxOf(other, new Scripted((items) => decide("click", by(items, "Reply"))), new StubHelper(), 4), newTask("click the 'Attach File' button in the toolbar of the open reply"));
  expect(t1.status).toBe("failed");
  const inert = new Inbox(["New Email", "Attach File"]); // the press does nothing visible
  const t2 = await runTask(ctxOf(inert, new Scripted((items) => decide("click", by(items, "Attach File"))), new StubHelper(), 4), newTask("click the 'Attach File' button in the toolbar of the open reply"));
  expect(t2.status).toBe("failed");
});

test("'reply' as a noun is not an order to send (every typing step of an email-reply draft once failed 'the message was never sent')", () => {
  expect(sendIntent("click in the empty first line of the open reply's message body and type the reply text that says: Dear Angela, hi")).toBe(false);
  expect(sendIntent("click the Reply button in the toolbar")).toBe(false);
  expect(sendIntent("click Reply")).toBe(false);
  // as a verb it still is one
  expect(sendIntent("reply to Sohan: see you at 6")).toBe(true);
  expect(sendIntent("Reply to the message from Mum saying thanks")).toBe(true);
  expect(sendIntent("open the chat with Sohan and send a message that says: hi")).toBe(true);
});

test("a press the app ignores in the background (Outlook's Reply) is made once more with the app in front", async () => {
  class BackgroundDeaf extends Inbox {
    fgClicks = 0;
    async click(a: string, w: WindowRef, t: string, foreground = false) {
      if (!foreground) { this.clicks.push("bg"); return OK; } // reports success, changes nothing
      this.fgClicks++;
      this.els.push({ index: 70, parent: 0, depth: 1, role: "AXButton", label: "Send", token: "t70", actions: ["AXPress"], frame: { x: 0, y: 0, w: 40, h: 20 } });
      return OK;
    }
  }
  const app = new BackgroundDeaf(["New Email", "Reply"]);
  fronted.length = 0;
  const task = await runTask(ctxOf(app, new Scripted((items) => decide("click", by(items, "Reply"))), new StubHelper(), 8), newTask("click the Reply button in the reading pane toolbar"));
  expect(task.status).toBe("done");
  expect(app.fgClicks).toBe(1);
  expect(fronted).toEqual(["Microsoft Outlook"]);
  expect(task.counts.foreground).toBe(1);
});
