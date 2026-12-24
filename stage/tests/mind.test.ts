// Asking Oni (mind.ts), against a stand-in for Oni's server.
import { afterAll, beforeAll, expect, test } from "bun:test";
import { endTalk, getReady, NoAnswer, think, type Ask } from "../src/mind.ts";

const ask: Ask = { system: "s", user: "u", answer: { type: "object" } };
const seen: { method: string; path: string; body?: any }[] = [];
let reply: () => Response = () => Response.json({ answer: { ok: 1 }, model: "claude-haiku-5-5", ms: 3 });
let oni: ReturnType<typeof Bun.serve>;
const before = process.env.ONI_URL;
beforeAll(() => {
  oni = Bun.serve({ port: 0, hostname: "127.0.0.1", async fetch(req) {
    seen.push({ method: req.method, path: new URL(req.url).pathname, body: req.method === "POST" ? await req.json() : undefined });
    return reply();
  } });
  process.env.ONI_URL = `http://127.0.0.1:${oni.port}`;
});
afterAll(() => { oni.stop(true); process.env.ONI_URL = before; });

test("a question goes to Oni as it is, and costs nothing", async () => {
  const r = await think<{ ok: number }>({ ...ask, careful: true, effort: "high" });
  expect(r).toMatchObject({ input: { ok: 1 }, model: "claude-haiku-5-5", costUsd: 0 });
  expect(seen.at(-1)).toEqual({ method: "POST", path: "/stage/ask", body: { ...ask, careful: true, effort: "high" } });
});

test("a limit or a missing login is told apart from a blip: asking again cannot help", async () => {
  const failure = async (r: () => Response) => { reply = r; const e = await think(ask).catch((x) => x); expect(e).toBeInstanceOf(NoAnswer); return e as NoAnswer; };
  const limit = await failure(() => Response.json({ error: "usage limit reached", kind: "rate_limit" }, { status: 503 }));
  expect([limit.hopeless, limit.message]).toEqual([true, "Oni cannot think for Stage: usage limit reached"]);
  expect((await failure(() => Response.json({ error: "no usable answer twice", kind: "engine_error" }, { status: 503 }))).hopeless).toBe(false);
  expect((await failure(() => new Response("<html>", { status: 500 }))).hopeless).toBe(false);
  expect((await failure(() => new Response("{}", { status: 404 }))).message).toContain("restart it");
  const up = process.env.ONI_URL;
  process.env.ONI_URL = "http://127.0.0.1:9";
  const off = await failure(() => new Response());
  expect([off.hopeless, off.message]).toEqual([true, "Oni cannot think for Stage: Oni is not running"]);
  process.env.ONI_URL = up;
});

test("a job announces itself, and a talk is closed", async () => {
  reply = () => Response.json({});
  getReady(ask);
  endTalk("phone-1");
  for (let i = 0; i < 50 && seen.length < 8; i++) await Bun.sleep(10);
  expect(seen.slice(-2).map((s) => `${s.method} ${s.path}`).sort()).toEqual(["DELETE /stage/talks/phone-1", "POST /stage/ready"]);
});
