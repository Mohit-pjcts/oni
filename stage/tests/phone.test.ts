// Phone runs (phone.ts): the loop over iPhone Mirroring, offline. The phone and Oni are fakes:
// Oni is a script of turns, the phone records what it was asked to do. Also the server's /api/phone/* routes.
import { afterAll, beforeAll, expect, test } from "bun:test";
import type { Ask, Think } from "../src/mind.ts";
import { PhoneRunner, cuaKeys, fitImage, type PhoneAction, type PhoneIO, type PhoneTurn } from "../src/phone.ts";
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

const turn = (...actions: PhoneAction[]): PhoneTurn => ({ actions });
const finish = (f: PhoneTurn["finish"]): PhoneTurn => ({ finish: f });
const tap = (x: number, y: number): PhoneAction => ({ do: "tap", at: [x, y] });

/** plays `turns` in order and keeps every question it got */
function script(turns: PhoneTurn[]) {
  const requests: Ask[] = [];
  const model: Think = async (ask) => {
    requests.push(structuredClone(ask));
    const next = turns.shift();
    if (!next) throw new Error("model script ran out");
    return { input: next as any, model: "stand-in", ms: 1, costUsd: 0 };
  };
  return { model, requests };
}
const said = (a: Ask) => (a.user as any[])[0].text as string;

async function settle(r: PhoneRunner, id: string, until: string[]) {
  for (let i = 0; i < 200; i++) {
    const s = r.get(id)!;
    if (until.includes(s.status)) return s;
    await r.wait(id, s.version, 1);
  }
  throw new Error("run never settled");
}

test("a run acts on the phone, tells what each action did, and finishes with the answer", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    turn({ do: "key", text: "super+3" }, { do: "type", text: "Deliveroo" }, { do: "key", text: "Return" }),
    turn(tap(300, 700), { do: "long_press", at: [10, 20] }, { do: "swipe", at: [300, 900], to: [300, 300] }),
    finish({ status: "done", summary: "Top dish: Margherita, HK$98" }),
  ]);
  const r = new PhoneRunner(io, model);
  const s0 = r.start("read the top dish at Pizza Place in Deliveroo") as any;
  const s = await settle(r, s0.runId, ["done", "failed"]);
  expect([s.status, s.summary, s.actions]).toEqual(["done", "Top dish: Margherita, HK$98", 6]);
  expect(log.filter((l) => l !== "front")).toEqual(["key super+3", "type Deliveroo", "key Return", "tap 300,700", "long-press 10,20", "drag 300,900>300,300", "restore"]);
  // one talk with the careful model: the rules and the goal first, afterwards only what is new
  expect(requests.map((q) => [q.talk, q.first, q.careful])).toEqual([[s0.runId, true, true], [s0.runId, false, true], [s0.runId, false, true]]);
  expect(requests[0]!.system).toContain("Never make the final tap");
  expect(said(requests[0]!)).toContain("Deliveroo");
  expect(said(requests[1]!)).toBe("1. key: OK\n2. type: OK\n3. key: OK\nThe screen now:");
  for (const q of requests) expect((q.user as any[]).map((b) => b.type)).toEqual(["text", "image"]);
});

test("it stops on the final screen; approving makes that one tap and the run goes on to the confirmation", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    turn(tap(314, 1200)),
    finish({ status: "needs_approval", summary: "At checkout", approval: { action: "Place order", details: "1x Margherita HK$98, total HK$121, to 1 Main St, Visa 4242" } }),
    turn(tap(314, 1300)),
    finish({ status: "done", summary: "Order #A12 placed, arriving 19:40" }),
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
  // the approval comes with a fresh screenshot
  expect(said(requests[2]!)).toContain('approved "Place order"');
  expect((requests[2]!.user as any[])[1].type).toBe("image");
});

test("declining taps nothing more and asks the model nothing more", async () => {
  const { io, log } = fakePhone();
  const { model, requests } = script([
    finish({ status: "needs_approval", summary: "At checkout", approval: { action: "Pay", details: "total $10" } }),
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

test("after a failed action, the rest of its turn is not done", async () => {
  const { io, log } = fakePhone({ tap: "window gone" });
  const { model, requests } = script([turn(tap(1, 2), { do: "type", text: "x" }), finish({ status: "failed", summary: "couldn't tap" })]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("x") as any;
  expect((await settle(r, runId, ["done", "failed"])).status).toBe("failed");
  expect(log).not.toContain("type x");
  expect(said(requests[1]!)).toContain("1. tap: failed: window gone\n2. type: not done, because an earlier action failed");
});

test("finish together with actions, without the button's name, or no answer at all: refused, and the run carries on", async () => {
  const { io } = fakePhone();
  const { model, requests } = script([
    { ...turn(tap(5, 5)), ...finish({ status: "done", summary: "too soon" }) },
    finish({ status: "needs_approval", summary: "at checkout" }),
    {},
    finish({ status: "done", summary: "checked" }),
  ]);
  const r = new PhoneRunner(io, model);
  const { runId } = r.start("x") as any;
  expect((await settle(r, runId, ["done", "failed", "needs_approval"])).summary).toBe("checked");
  expect(requests.slice(1).map((q) => said(q).split("\n").at(-2)!.slice(0, 32))).toEqual(["finish was not accepted: it must", "finish was not accepted: its sta", "That held neither actions nor fi"]);
});

test("a replayed request finds its run again; stop ends a waiting run", async () => {
  const { io } = fakePhone();
  const { model } = script([finish({ status: "needs_approval", summary: "s", approval: { action: "Book", details: "d" } })]);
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
  expect(Math.max(big.width, big.height)).toBeLessThanOrEqual(2000);
});

// ---- the server routes ----
const TOKEN = "t";
const H = { "X-Stage-Token": TOKEN, "Content-Type": "application/json" };
let server: ReturnType<typeof startPanel>;
let base = "";
let locked = false;
const routePhone = fakePhone();
const routeModel = script([finish({ status: "needs_approval", summary: "s", approval: { action: "Place order", details: "total $5" } })]);
beforeAll(() => {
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
