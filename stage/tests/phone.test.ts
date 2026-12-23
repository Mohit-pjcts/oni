// Phone runs (phone.ts): the computer-toolset loop over iPhone Mirroring, offline. The phone and the model are fakes:
// the model is a script of turns, the phone records what it was asked to do. Also the server's /api/phone/* routes.
import type Anthropic from "@anthropic-ai/sdk";
import { afterAll, beforeAll, expect, test } from "bun:test";
import { PhoneRunner, cuaKeys, fitImage, type PhoneIO, type PhoneModel } from "../src/phone.ts";
import { startPanel } from "../src/server.ts";

function fakePhone(fail: Record<string, string> = {}) {
  const log: string[] = [];
  let shots = 0;
  const io: PhoneIO = {
    front: async () => { log.push("front"); return null; },
    shot: async () => ({ data: `img${++shots}`, width: 628, height: 1386 }),
    preview: async () => "jpeg",
    tap: async (x, y, n) => { log.push(`tap ${x},${y}${n > 1 ? ` x${n}` : ""}`); return fail.tap ?? null; },
    longPress: async (x, y) => { log.push(`long-press ${x},${y}`); return null; },
    drag: async (a, b, c, d) => { log.push(`drag ${a},${b}>${c},${d}`); return null; },
    scroll: async (x, y, dir, n) => { log.push(`scroll ${dir} ${n}`); return null; },
    type: async (t) => { log.push(`type ${t}`); return null; },
    key: async (k, r) => { log.push(`key ${k}${r > 1 ? ` x${r}` : ""}`); return null; },
    restore: async () => { log.push("restore"); },
  };
  return { io, log };
}

let ids = 0;
const use = (name: string, input: object, toolset = true) =>
  ({ type: "tool_use", id: `tu${++ids}`, name, input, ...(toolset ? { toolset_name: "computer" } : {}) }) as unknown as Anthropic.ContentBlock;
const turn = (...content: Anthropic.ContentBlock[]): Anthropic.Message =>
  ({ id: "m", type: "message", role: "assistant", model: "x", content, stop_reason: "tool_use", stop_sequence: null,
    usage: { input_tokens: 1000, output_tokens: 100, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 } }) as unknown as Anthropic.Message;
const finish = (input: object) => use("finish", input, false);

/** a model that plays `turns` in order and keeps every request it got */
function script(turns: Anthropic.Message[]) {
  const requests: Anthropic.MessageCreateParamsNonStreaming[] = [];
  const model: PhoneModel = async (p) => {
    requests.push(structuredClone(p));
    const next = turns.shift();
    if (!next) throw new Error("model script ran out");
    return next;
  };
  return { model, requests };
}

async function settle(r: PhoneRunner, id: string, until: string[]) {
  for (let i = 0; i < 200; i++) {
    const s = r.get(id)!;
    if (until.includes(s.status)) return s;
    await r.wait(id, s.version, 1);
  }
  throw new Error("run never settled");
}

test("a run acts on the phone, answers every call with the computer toolset's name, and finishes with the answer", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    turn(use("key", { text: "super+3" }), use("type", { text: "Deliveroo" }), use("key", { text: "Return" })),
    turn(use("left_click", { coordinate: [300, 700] }), use("right_click", { coordinate: [10, 20] })),
    turn(finish({ status: "done", summary: "Top dish: Margherita, HK$98" })),
  ]);
  const r = new PhoneRunner(io, model);
  const s0 = r.start("read the top dish at Pizza Place in Deliveroo");
  expect(s0.ok).toBe(true);
  const s = await settle(r, (s0 as any).runId, ["done", "failed"]);
  expect(s.status).toBe("done");
  expect(s.summary).toBe("Top dish: Margherita, HK$98");
  expect(s.actions).toBe(5);
  expect(log.filter((l) => l !== "front")).toEqual(["key super+3", "type Deliveroo", "key Return", "tap 300,700", "long-press 10,20", "restore"]);
  // the first request: the goal and a screenshot; the model is Sonnet 5.5 with the toolset and finish
  expect(requests[0]!.model).toBe("claude-sonnet-5-5");
  expect((requests[0]!.tools as any[]).map((t) => t.type ?? t.name)).toEqual(["computer_toolset_20260801", "finish"]);
  const firstUser = requests[0]!.messages[0]!.content as any[];
  expect(firstUser[0].text).toContain("Deliveroo");
  expect(firstUser[1].type).toBe("image");
  // the second request answers all three calls, each echoing toolset_name, the new screen on the last one only
  const results = (requests[1]!.messages[2]!.content as any[]);
  expect(results.map((x) => x.toolset_name)).toEqual(["computer", "computer", "computer"]);
  expect(results[0].content).toBe("OK");
  expect(results[2].content.map((b: any) => b.type)).toEqual(["text", "image"]);
  expect(s.costUsd).toBeGreaterThan(0);
});

test("it stops on the final screen; approving makes that one tap and the run goes on to the confirmation", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    turn(use("left_click", { coordinate: [314, 1200] })),
    turn(finish({ status: "needs_approval", summary: "At checkout", approval: { action: "Place order", details: "1x Margherita HK$98, total HK$121, to 1 Main St, Visa 4242" } })),
    turn(use("left_click", { coordinate: [314, 1300] })),
    turn(finish({ status: "done", summary: "Order #A12 placed, arriving 19:40" })),
  ]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("order a margherita from Pizza Place") as any;
  const waiting = await settle(r, runId, ["needs_approval", "done", "failed"]);
  expect(waiting.status).toBe("needs_approval");
  expect(waiting.approval).toEqual({ action: "Place order", details: "1x Margherita HK$98, total HK$121, to 1 Main St, Visa 4242" });
  expect(waiting.screen).toBe("jpeg");
  expect(log).toContain("restore"); // the user's app is back while they decide
  expect(log.filter((l) => l.startsWith("tap"))).toEqual(["tap 314,1200"]);
  expect(r.start("another job").ok).toBe(false); // one phone run at a time, waiting ones included

  expect(waiting.approvalSeq).toBe(1);
  expect(r.confirm(runId, true, 2)).toMatchObject({ ok: false, stale: true }); // an answer to some other final screen
  expect(r.confirm(runId, true, 1)).toEqual({ ok: true });
  const done = await settle(r, runId, ["done", "failed"]);
  expect(done.status).toBe("done");
  expect(done.summary).toContain("#A12");
  expect(log.filter((l) => l.startsWith("tap"))).toEqual(["tap 314,1200", "tap 314,1300"]);
  // the approval answered the finish call itself, with a fresh screenshot
  const answer = (requests[2]!.messages.at(-1)!.content as any[])[0];
  expect(answer.type).toBe("tool_result");
  expect(answer.content[0].text).toContain('approved "Place order"');
  expect(answer.content[1].type).toBe("image");
});

test("declining taps nothing more and asks the model nothing more", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    turn(finish({ status: "needs_approval", summary: "At checkout", approval: { action: "Pay", details: "total $10" } })),
  ]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("buy it") as any;
  await settle(r, runId, ["needs_approval"]);
  expect(r.confirm(runId, false)).toEqual({ ok: true });
  const s = r.get(runId)!;
  expect(s.status).toBe("declined");
  expect(s.summary).toContain("nothing was tapped");
  expect(requests.length).toBe(1);
  expect(log.filter((l) => l.startsWith("tap"))).toEqual([]);
  expect(r.confirm(runId, true).ok).toBe(false); // nothing waiting any more
});

test("after a failed action, the rest of the batch is answered as not executed (the API's rule)", async () => {
  const { io, log } = fakePhone({ tap: "window gone" });
  const { model, requests } = script([
    turn(use("left_click", { coordinate: [1, 2] }), use("type", { text: "x" })),
    turn(finish({ status: "failed", summary: "couldn't tap" })),
  ]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("x") as any;
  const s = await settle(r, runId, ["done", "failed"]);
  expect(s.status).toBe("failed");
  expect(log).not.toContain("type x");
  const results = requests[1]!.messages.at(-1)!.content as any[];
  expect(results[0].is_error).toBe(true);
  expect(results[0].content).toContain("window gone");
  expect(results[1]).toMatchObject({ is_error: true, content: "Not executed: an earlier computer action in this turn failed.", toolset_name: "computer" });
});

test("finish sent together with actions is refused and the run carries on", async () => {
  const { io } = fakePhone();
  const { model, requests } = script([
    turn(use("left_click", { coordinate: [5, 5] }), finish({ status: "done", summary: "too soon" })),
    turn(finish({ status: "done", summary: "checked" })),
  ]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("x") as any;
  const s = await settle(r, runId, ["done", "failed"]);
  expect(s.summary).toBe("checked");
  const results = requests[1]!.messages.at(-1)!.content as any[];
  expect(results[1]).toMatchObject({ is_error: true });
  expect(results[1].toolset_name).toBeUndefined(); // finish is our own tool, not the toolset's
});

test("a replayed request finds its run again; stop ends a waiting run", async () => {
  const { io } = fakePhone();
  const { model } = script([turn(finish({ status: "needs_approval", summary: "s", approval: { action: "Book", details: "d" } }))]);
  const r = new PhoneRunner(io, model);
  const a = r.start("book it", "call-1") as any;
  const b = r.start("book it", "call-1") as any;
  expect(b.runId).toBe(a.runId);
  expect(b.replay).toBe(true);
  await settle(r, a.runId, ["needs_approval"]);
  expect(r.stop()).toBe(true);
  expect(r.get(a.runId)!.status).toBe("stopped");
  expect(r.start("next").ok).toBe(true);
});

test("key names and screenshot sizes", () => {
  expect(cuaKeys("super+3")).toEqual(["cmd", "3"]);
  expect(cuaKeys("Return")).toEqual(["return"]);
  expect(cuaKeys("ctrl+shift+a")).toEqual(["ctrl", "shift", "a"]);
  expect(cuaKeys("BackSpace")).toEqual(["delete"]);
  expect(fitImage(628, 1386)).toEqual({ width: 628, height: 1386 }); // the window's own 2x size fits
  const big = fitImage(1256, 2772);
  expect(Math.ceil(big.width / 28) * Math.ceil(big.height / 28)).toBeLessThanOrEqual(4784);
  expect(Math.max(big.width, big.height)).toBeLessThanOrEqual(2576);
});

// ---- the server routes ----
const TOKEN = "t";
const H = { "X-Stage-Token": TOKEN, "Content-Type": "application/json" };
let server: ReturnType<typeof startPanel>;
let base = "";
let locked = false;
const routePhone = fakePhone();
const routeModel = script([turn(finish({ status: "needs_approval", summary: "s", approval: { action: "Place order", details: "total $5" } }))]);
beforeAll(() => {
  process.env.TYPESAFE_API_KEY ||= "test";
  server = startPanel(0, TOKEN, { locked: async () => locked, phone: new PhoneRunner(routePhone.io, routeModel.model) });
  base = `http://127.0.0.1:${server.port}`;
});
afterAll(() => server.stop(true));

test("/api/phone/*: start, long-poll to the final screen, decline; locked and bad requests refused", async () => {
  expect((await fetch(`${base}/api/phone/run`, { method: "POST", headers: H, body: "{}" })).status).toBe(400);
  locked = true;
  expect(await (await fetch(`${base}/api/phone/run`, { method: "POST", headers: H, body: JSON.stringify({ goal: "x" }) })).json()).toMatchObject({ ok: false, locked: true });
  locked = false;
  const started = await (await fetch(`${base}/api/phone/run`, { method: "POST", headers: H, body: JSON.stringify({ goal: "order lunch", clientRunId: "c1" }) })).json() as any;
  expect(started.ok).toBe(true);
  let reply: any;
  for (let v = -1, i = 0; i < 20; i++) {
    reply = await (await fetch(`${base}/api/phone/runs/${started.runId}?since=${v}&wait=2`, { headers: H })).json();
    v = reply.version;
    if (reply.run.status !== "running") break;
  }
  expect(reply.run.status).toBe("needs_approval");
  expect(reply.run.approval.action).toBe("Place order");
  const state = await (await fetch(`${base}/api/state`, { headers: H })).json() as any;
  expect(state.phone).toMatchObject({ runId: started.runId, status: "needs_approval" });
  expect((await fetch(`${base}/api/phone/confirm`, { method: "POST", headers: H, body: JSON.stringify({ runId: started.runId }) })).status).toBe(400);
  expect(await (await fetch(`${base}/api/phone/confirm`, { method: "POST", headers: H, body: JSON.stringify({ runId: started.runId, approve: false }) })).json()).toEqual({ ok: true });
  const after = await (await fetch(`${base}/api/phone/runs/${started.runId}`, { headers: H })).json() as any;
  expect(after.run.status).toBe("declined");
  expect((await fetch(`${base}/api/phone/runs/nope`, { headers: H })).status).toBe(404);
  expect((await fetch(`${base}/api/phone/run`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).status).toBe(401);
});
