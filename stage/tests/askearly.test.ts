// The model starts on a page while the page is still being watched, and only an answer to the settled page counts (src/loop.ts, askEarly).
import { expect, test } from "bun:test";
import { mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { AxElement, Brain, Driver, Helper, Task, WindowRef } from "../src/contracts.ts";
import { RunLogger } from "../src/logger.ts";
import { runTask } from "../src/loop.ts";
import type { PilotInput } from "../src/pilot.ts";

const el = (index: number, parent: number | undefined, role: string, label: string): AxElement =>
  ({ index, parent, depth: parent === undefined ? 0 : parent + 1, role, label, token: `t${index}`, actions: ["AXPress"], frame: { x: 10, y: 10 + index * 30, w: 200, h: 20 } }) as AxElement;

/** a page that shows `count` after `changesAt` reads and stops loading after `loadedAt` */
async function job(changesAt: number, loadedAt: number) {
  const win: WindowRef = { pid: 1, windowId: 1, app: "Safari", title: "Travel" };
  let reads = 0;
  const asked: { at: number; input: PilotInput }[] = [];
  const driver = {
    win, async ensureSession() {}, async endSession() {}, async listApps() { return []; }, async listWindows() { return { windows: [] }; },
    async observe(agent: string, w: WindowRef) {
      const n = ++reads, count = n > changesAt ? "11 results" : "0 results";
      const els = [el(0, undefined, "AXWindow", "Travel"), el(1, 7, "AXButton", n > loadedAt ? "Reload this page" : "Stop loading this page"), el(2, 0, "AXWebArea", "Travel"),
        el(3, 2, "AXLink", "Home"), el(4, 2, "AXLink", "Books"), el(5, 2, "AXStaticText", count), el(6, 2, "AXLink", "Next"), el(7, 0, "AXToolbar", "")];
      return { agent, window: w, truncated: false, ms: 1, elements: els };
    },
  } as unknown as Driver;
  const helper = {
    canEscalate: false, async plan() { return { steps: [], costUsd: 0, ms: 0, source: "none" }; }, async writeText() { return { text: "", costUsd: 0, ms: 0 }; },
    async verify() { return { achieved: false, answer: "", reason: "", costUsd: 0, ms: 0 }; },
    async pilot(input: PilotInput) {
      asked.push({ at: reads, input });
      await Bun.sleep(120);
      const n = input.outline.match(/(\d+) results/)![1]!;
      return { status: "done", steps: [], answer: n, evidence: `${n} results`, costUsd: 0.001, ms: 120, model: "x" };
    },
  } as unknown as Helper;
  const dir = mkdtempSync(join(tmpdir(), "runs-"));
  const task: Task = { id: "t1", agent: "Mint-3", app: "Safari", goal: "report how many results the page shows", brain: "jev", status: "queued", steps: 0, seconds: 0,
    cost: { decisionsUsd: 0, helperUsd: 0 }, counts: { decisions: 0, actions: 0, helperCalls: 0, gated: 0, foreground: 0, scripted: 0 }, decideMs: [], llmCalls: [] };
  const done = await runTask({ runId: "test", driver, brain: { kind: "jev", model: "x" } as Brain, helper, signal: new AbortController().signal, win, sleep: (ms: number) => Bun.sleep(ms / 10), log: new RunLogger("t", dir) }, task);
  const log = readFileSync(join(dir, readdirSync(dir)[0]!, "steps.jsonl"), "utf8").trim().split("\n").map((x) => JSON.parse(x));
  return { done, asked, loadedAt, ahead: log.find((x) => x.type === "helper" && x.what === "verify")?.ahead };
}

test("a page that stays as it is while it loads is read once, before it has finished loading", async () => {
  const r = await job(0, 6);
  expect(r.done.status).toBe("done");
  expect(r.done.answer ?? "").toContain("11");
  expect(r.asked.length).toBe(1);
  expect(r.asked[0]!.at).toBeLessThanOrEqual(r.loadedAt);
  expect(r.ahead).toBeGreaterThan(0);
});

test("a page that changes afterwards is read again: the first answer is not used, but it is paid for", async () => {
  const r = await job(4, 7);
  expect(r.done.answer ?? "").toContain("11");
  expect(r.asked.length).toBe(2);
  expect(r.done.cost.helperUsd).toBeCloseTo(0.002);
});
