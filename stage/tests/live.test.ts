// Live mode: the agents work while the user is still speaking. Offline: the words, the plain commands, and the talk key's
// path through the server with a fake session. (src/livejobs.ts speaks real sentences to the real engine.)
import { afterAll, afterEach, beforeAll, beforeEach, expect, test } from "bun:test";
import { LiveTalk, firstOrder, isEmailSend, lastOrder, plainCommand, startsLive } from "../src/live.ts";
import { refind, searchAddress, searchByAddress } from "../src/pilot.ts";
import { startPanel } from "../src/server.ts";
import type { Explainer } from "../src/explain.ts";
import type { CliDriver } from "../src/driver.ts";

const apps = (n: string) => ({ safari: "Safari", notes: "Notes", calculator: "Calculator" })[n.toLowerCase()];
const never = new AbortController().signal;

test("one sentence is read as separate orders; a control's own 'and' stays in its name", () => {
  expect(firstOrder("open Safari and go to example.com")).toMatchObject({ order: "open Safari", more: true });
  expect(firstOrder("go to example.com/list tick the first box")).toMatchObject({ order: "go to example.com/list", more: true });
  expect(firstOrder("click Save and Close").more).toBe(false);
  expect(lastOrder("open Calculator and work out 12 times 3")).toBe("work out 12 times 3");
});

test("plain orders need no model; unclear ones are left to it", () => {
  expect(plainCommand("okay open Safari", apps)).toEqual({ do: "open_app", app: "Safari" });
  expect(plainCommand("go to books dot com", apps)).toEqual({ do: "open_url", url: "https://books.com" });
  expect(plainCommand("then open the travel category", apps)).toEqual({ do: "click", name: "travel" });
  expect(plainCommand("go back", apps)).toEqual({ do: "back" });
  for (const w of ["open the second link", "click it", "reply that I am late", "open the one below"]) expect(plainCommand(w, apps)).toBeUndefined();
});

test("only an order for the screen starts early: questions, reminders and unfinished words wait for Oni", () => {
  for (const w of ["open Safari", "okay go to youtube", "scroll down", "type hello"]) expect(startsLive(w)).toBe(true);
  for (const w of ["open", "open the", "what is on my calendar", "email my teacher", "start a timer", "remind me to open the door", "open a new chat"]) expect(startsLive(w)).toBe(false);
  expect(isEmailSend("open Gmail and send an email to my teacher")).toBe(true);
});

test("words are handed over once, not in the middle of an order, and a rewritten word is new again", async () => {
  const t = new LiveTalk();
  t.hear("open");
  const waiting = t.next(never);
  let handed = false;
  void waiting.then(() => { handed = true; });
  await Bun.sleep(450);
  expect(handed).toBe(false); // "open" is not an order yet
  t.hear("open Notes");
  expect(await waiting).toBe(true);
  t.markSeen();
  expect(t.fresh).toBe("");
  t.hear("open Notes no wait open Safari");
  expect(t.changedMind).toBe(true);
  expect(t.fresh).toBe("no wait open Safari");
  t.markSeen();
  t.hear("open Notes no wait open Stocks", true);
  expect(t.fresh).toBe("Stocks");
  t.markSeen();
  expect(await t.next(never)).toBe(false); // finished, nothing new
});

test("a number is given time to end, and the pause is read from the sound", async () => {
  const t = new LiveTalk();
  t.hear("work out 317 times 20");
  let handed = false;
  void t.next(never).then(() => { handed = true; });
  await Bun.sleep(700);
  expect(handed).toBe(false); // "twenty" … "seven"
  t.hear("work out 317 times 27", true);
  const s = new LiveTalk();
  s.sound(true); s.hear("open Notes");
  let early = false;
  const go = s.next(never).then((x) => { early = true; return x; });
  for (let i = 0; i < 5; i++) { await Bun.sleep(100); s.sound(true); }
  expect(early).toBe(false); // still speaking, though no new words came
  expect(await go).toBe(true);
});

test("the same words written another way are not new, a changed one is", () => {
  const t = new LiveTalk();
  t.hear("Open Calculator. Work out 317 times 26");
  t.markSeen();
  t.hear("Open Calculator, workout three hundred and seventeen times twenty-six, then subtract 100.");
  expect(t.fresh).toBe("then subtract 100.");
  t.hear("Open Calculator. Work out 370 times 26");
  expect(t.fresh).toBe("370 times 26");
});

test("a sum said in words is read in digits, other words stay as they are", () => {
  const t = new LiveTalk();
  t.hear("Work out three hundred and seventeen times twenty-six, then subtract one hundred.");
  expect(t.text).toBe("Work out 317 times 26, then subtract 100.");
  t.hear("open the first one and search for seven brides");
  expect(t.text).toBe("open the first one and search for seven brides");
});

test("after the keys are let go nothing starts until the last words are here", async () => {
  const t = new LiveTalk();
  t.hear("tell me how many repositories I");
  t.closing();
  let early = false;
  const go = t.next(never).then((x) => { early = true; return x; });
  await Bun.sleep(500);
  expect(early).toBe(false);
  t.hear("tell me how many repositories I have", true);
  expect(await go).toBe(true);
});

test("a corrected order replaces the one before it, and \"look up\" searches", () => {
  const next = (w: string) => plainCommand(firstOrder(w).order, () => undefined);
  expect(next("Look up MrBeast. Wait, no. Look up Sidemen.")).toEqual({ do: "search", words: "Sidemen" });
  expect(next("Look up basketball. Open Instagram.")).toEqual({ do: "search", words: "basketball" });
  expect(next("Open Instagram.")).toEqual({ do: "open_url", url: "https://www.instagram.com" });
  // a correction of another kind: nothing of it is done without the pilot
  expect(firstOrder("Click Delete. Wait, no. Scroll up").order).toBe("Click Delete. Wait, no. Scroll up");
  expect(startsLive("Look up Sidemen")).toBe(false);
  expect(startsLive("Look up Sidemen", true)).toBe(true);
  expect(startsLive("look up", true)).toBe(false);
});

test("orders are told apart by a full stop or a comma too, but not inside a text to type", () => {
  expect(firstOrder("Open GitHub. Go to my profile").order).toBe("Open GitHub");
  expect(firstOrder("open YouTube, search for MrBeast").order).toBe("open YouTube");
  expect(firstOrder("type hello, open the door").more).toBe(false);
});

test("sums are read the way speech recognition writes them", () => {
  const t = new LiveTalk();
  t.hear("Open calculator and workout 317×26");
  expect(t.text).toBe("Open calculator and work out 317 times 26");
  expect(lastOrder(t.text)).toBe("work out 317 times 26");
});

test("typing into a known site's search box becomes its search address; other boxes and sites are left alone", () => {
  const bar = (value: string) => [{ index: 1, depth: 1, role: "AXTextField", label: "smart search field", value, actions: [] }] as any;
  const steps = [{ do: "click", name: "Search" }, { do: "type", name: "Search Wikipedia", text: "Lion Rock" }, { do: "press_enter", name: "Search Wikipedia" }] as any;
  expect(searchByAddress(steps, bar("https://en.wikipedia.org/wiki/Main_Page"))).toEqual([{ do: "open_url", text: "https://en.wikipedia.org/w/index.php?search=Lion%20Rock" }]);
  expect(searchByAddress(steps, bar("https://example.com"))).toBe(steps);
  // YouTube's box has no name, and later its own text for one: known by what it is
  const again = [{ do: "click" as const, name: "Clear search query", ref: 1 }, { do: "type" as const, name: "MrBeast", ref: 2, text: "Sidemen" }, { do: "press_enter" as const, name: "MrBeast", ref: 2 }];
  expect(searchByAddress(again, bar("https://www.youtube.com/results?search_query=MrBeast"), (s) => (s.ref === 2 ? "AXComboBox" : "AXButton"))).toEqual([{ do: "open_url", text: "https://www.youtube.com/results?search_query=Sidemen" }]);
  expect(searchAddress(bar("mail.google.com/mail/u/0"), "x")).toBeUndefined(); // a search of the mail is not a web search
});

test("one of several links with the same name is found again by its place in the list, not by where it was", () => {
  const link = (index: number, y: number) => ({ index, depth: 1, role: "AXLink", label: "(about)", token: `t${index}`, frame: { x: 0, y, w: 50, h: 10 }, actions: [] }) as any;
  const then = [link(1, 100), link(2, 300)], now = [link(1, -100), link(2, 100)]; // scrolled: the second stands where the first was
  expect(refind(now, then[0], then)?.index).toBe(1);
});

// ---------- the talk key ----------
const TOKEN = "live-token";
let said: string[] = [], heard: LiveTalk[] = [], toOni: string[] = [];
let outcome: { status: string; answer?: string; reason?: string } = { status: "done", answer: "Opened." };
let panel: ReturnType<typeof startPanel>, oni: ReturnType<typeof Bun.serve>, ws: WebSocket;
const before = process.env.ONI_URL;
const send = (m: object) => ws.send(JSON.stringify(m));
const until = async (c: () => boolean) => { for (let i = 0; i < 200 && !c(); i++) await Bun.sleep(10); expect(c()).toBe(true); };
beforeAll(async () => {
  process.env.TYPESAFE_API_KEY ||= "test";
  oni = Bun.serve({ port: 0, hostname: "127.0.0.1", fetch: async (r) => {
    if (new URL(r.url).pathname === "/hotkey/turn") toOni.push(JSON.stringify(await r.json()));
    return Response.json({ type: "message", content: "From Oni." });
  } });
  process.env.ONI_URL = `http://127.0.0.1:${oni.port}`;
  const onstage = (() => ({ inLesson: false, explained: 0, peekScreenshot: async () => undefined, ask: async () => ({ ok: true, steps: [] }), begin() {}, go() {}, dismiss() {}, discard() {}, say(t: string) { said.push(t); } })) as unknown as (s: unknown) => Explainer;
  const live = (async (o: any) => {
    heard.push(o.talk);
    while (!o.talk.final && !o.signal.aborted) await Bun.sleep(5);
    const t = { id: "t1", agent: "Mint-3", app: "Notes", goal: o.talk.text, brain: "jev", status: outcome.status, steps: 1, seconds: 1, cost: { decisionsUsd: 0, helperUsd: 0 }, counts: { decisions: 0, actions: 1, helperCalls: 0, gated: 0, foreground: 0, scripted: 0 }, decideMs: [], llmCalls: [], answer: outcome.answer, ...(outcome.reason ? { exception: { code: "not_achieved", reason: outcome.reason } } : {}) };
    return { task: t, totals: { tasks: 1, done: 1, failed: 0, seconds: 1, decisionsUsd: 0, helperUsd: 0, decisions: 0, actions: 1, medianDecideMs: 0 } };
  }) as any;
  const driver = { medianClickMs: () => 0, fast: { on: false }, counts: {}, cuaCursors: true, listApps: async () => [], listWindows: async () => ({ windows: [] }) } as unknown as CliDriver;
  panel = startPanel(0, TOKEN, { driver, live, onstage, locked: async () => false });
  ws = new WebSocket(`ws://127.0.0.1:${panel.port}/overlay?token=${TOKEN}`);
  await new Promise<void>((res, rej) => { ws.onopen = () => res(); ws.onerror = () => rej(new Error("socket")); });
});
afterAll(() => { ws.close(); panel.stop(true); oni.stop(true); if (before === undefined) delete process.env.ONI_URL; else process.env.ONI_URL = before; });
beforeEach(() => { said = []; heard = []; toOni = []; outcome = { status: "done", answer: "Opened." }; });
afterEach(async () => { await Bun.sleep(20); });

test("the agents start while the key is still held, hear every later word, and answer when it is let go", async () => {
  send({ type: "begin" });
  send({ type: "partial", text: "open" });
  await Bun.sleep(30);
  expect(heard.length).toBe(0);
  send({ type: "partial", text: "open Notes" });
  await until(() => heard.length === 1);
  send({ type: "partial", text: "open Notes and make a new one" });
  await until(() => heard[0]!.text.endsWith("new one"));
  expect(heard[0]!.final).toBe(false);
  send({ type: "ask", text: "open Notes and make a new one now" });
  await until(() => said.length > 0);
  expect(heard.length).toBe(1);
  expect(heard[0]!.text).toBe("open Notes and make a new one now");
  expect(toOni).toEqual([]); // nothing is done twice
});

test("a question is not started early: the whole sentence goes to Oni", async () => {
  send({ type: "begin" });
  send({ type: "partial", text: "what is on my calendar" });
  send({ type: "ask", text: "what is on my calendar today" });
  await until(() => toOni.length === 1);
  expect(heard.length).toBe(0);
});

test("an email that needs the user's yes is handed to Oni with what was already done", async () => {
  outcome = { status: "failed", reason: "the email is ready but not sent: sending an email needs your OK in Oni" };
  send({ type: "begin" });
  send({ type: "partial", text: "open Mail" });
  await until(() => heard.length === 1);
  send({ type: "ask", text: "open Mail and write to my teacher that I am ill" });
  await until(() => toOni.length === 1);
  expect(toOni[0]).toContain("already did this");
});

test("words that arrive after the key was let go start nothing; saying only 'stop' stops the session", async () => {
  send({ type: "partial", text: "open Notes" });
  await Bun.sleep(40);
  expect(heard.length).toBe(0);
  send({ type: "begin" });
  send({ type: "partial", text: "open Notes" });
  await until(() => heard.length === 1);
  heard[0]!.markSeen();
  send({ type: "partial", text: "open Notes stop" });
  send({ type: "ask", text: "open Notes stop" });
  await until(() => said.length > 0);
});
