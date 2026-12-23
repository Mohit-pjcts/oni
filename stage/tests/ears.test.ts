// What the user says, written out by ElevenLabs (src/ears.ts), against a fake of its line. Never the real one.
import { afterAll, beforeEach, expect, test } from "bun:test";
import { Ears, earsReady, keyterms, loudness } from "../src/ears.ts";

let got: any[] = [], answer: (m: any, send: (x: object) => void) => void = () => {};
const line = Bun.serve({
  port: 0, hostname: "127.0.0.1", fetch: (r, s) => (s.upgrade(r) ? undefined : new Response("no")),
  websocket: {
    open(ws) { setTimeout(() => ws.send(JSON.stringify({ message_type: "session_started" })), 30); },
    message(ws, raw) { const m = JSON.parse(String(raw)); got.push(m); answer(m, (x) => ws.send(JSON.stringify(x))); },
  },
});
afterAll(() => line.stop(true));
beforeEach(() => { got = []; });
const tone = (loud: number) => new Uint8Array(Int16Array.from({ length: 1600 }, (_, i) => Math.sin(i / 5) * 32767 * loud).buffer);
const listen = (o: object = {}) => { const heard: string[] = []; return { heard, ears: new Ears({ key: "k", url: `ws://127.0.0.1:${line.port}`, onText: (t) => heard.push(t), ...o }) }; };

test("sound from before the line is open is not lost, and the finished text comes after the keys are let go", async () => {
  answer = (m, send) => { if (m.commit) send({ message_type: "committed_transcript", text: "Open GitHub." }); else send({ message_type: "partial_transcript", text: "Open" }); };
  const { heard, ears } = listen();
  ears.hear(tone(0.3)); ears.hear(tone(0.3));
  expect(await ears.finish()).toBe("Open GitHub.");
  expect(got.map((m) => m.commit)).toEqual([false, false, true]);
  expect(heard).toContain("Open");
});

test("a part that was finished on the way stays in front of what follows", async () => {
  answer = (m, send) => send(m.commit ? { message_type: "committed_transcript", text: "and scroll down." } : { message_type: "committed_transcript", text: "Open Notes" });
  const { ears } = listen();
  ears.hear(tone(0.3));
  await Bun.sleep(80);
  expect(await ears.finish()).toBe("Open Notes and scroll down.");
});

test("a broken line gives no text, so the Mac's own words are used", async () => {
  let told = 0;
  answer = (_, send) => send({ message_type: "transcriber_error", error: "broken" });
  const { ears } = listen({ onFail: () => told++ });
  ears.hear(tone(0.3));
  await Bun.sleep(80);
  expect(ears.failed).toBe(true);
  expect(told).toBe(1);
  expect(await ears.finish()).toBeUndefined();
  expect(earsReady("")).toBe(false);
});

test("a voice is told from a quiet room, and the list of names stays within what is accepted", () => {
  const sounds: boolean[] = [];
  answer = () => {};
  const { ears } = listen({ onSound: (l: boolean) => sounds.push(l) });
  for (const l of [0.001, 0.001, 0.2, 0.2, 0.001]) ears.hear(tone(l));
  ears.drop();
  expect(sounds).toEqual([false, false, true, true, false]);
  expect(loudness(tone(0))).toBe(0);
  const names = keyterms(Array.from({ length: 300 }, (_, i) => `Application ${i}`));
  expect(names).toContain("GitHub");
  expect(names.length).toBeLessThanOrEqual(100);
  expect(names.join("").length).toBeLessThanOrEqual(1000);
});
