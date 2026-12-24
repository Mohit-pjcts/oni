// The live test: the words of a sentence arrive one by one at speaking speed, as speech recognition would give them, and the
// clock shows how long after an instruction was SAID it was carried out. Practice pages and Calculator only; nothing is sent.
// Live mode works in front of the user, so this runs only while nobody is using the Mac (--here: run anyway).
//   bun run src/livejobs.ts [--only name] [--here]
import { frontApp, userIdle, windowsOf } from "./apps.ts";
import { OniBrain } from "./decide.ts";
import { CliDriver } from "./driver.ts";
import { CodeFirstHelper } from "./helper.ts";
import { LiveTalk } from "./live.ts";
import { RunLogger } from "./logger.ts";
import { runLive } from "./manager.ts";
import { outline } from "./pilot.ts";

const WORDS_PER_S = 2.6; // ordinary speech
/** say: the sentence, "|" = a pause of 0.7 s */
interface Case { name: string; say: string; check: (text: string, answer: string) => boolean }
const A = 101 + Math.floor(Math.random() * 800), B = 12 + Math.floor(Math.random() * 80); // new numbers each time: an old result cannot pass
const CASES: Case[] = [
  { name: "books", say: "open Safari and go to books.toscrape.com | then open the travel category | now go back and open the mystery category", check: (t) => /Mystery/.test(t) && /\b32\b/.test(t) },
  { name: "change", say: "open Safari and go to the-internet.herokuapp.com/checkboxes | tick the first checkbox | no wait untick both of them", check: (t) => (t.match(/checkbox "checkbox \d" \(off\)/g) ?? []).length === 2 },
  { name: "search", say: "open Safari and go to wikipedia.org | then open the English one and search for Lion Rock", check: (t) => /# Lion Rock|Lion Rock - Wikipedia/.test(t) },
  { name: "sum", say: `open Calculator | and work out ${A} times ${B}`, check: (t) => t.replace(/,/g, "").includes(String(A * B)) },
];
const arg = (n: string) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
if (!process.argv.includes("--here") && (await userIdle()) < 90) {
  console.log("someone is using this Mac: not now");
  process.exit(0);
}
const driver = new CliDriver();
await driver.listApps(); // the running Stage has the list already
const was = await frontApp();
for (const c of CASES.filter((x) => !arg("--only") || x.name === arg("--only"))) {
  const talk = new LiveTalk();
  const runId = `live-test-${c.name}-${Date.now()}`;
  const log = new RunLogger(runId);
  const ac = new AbortController();
  const cap = setTimeout(() => ac.abort(), 60_000);
  const t0 = performance.now();
  const at = () => ((performance.now() - t0) / 1000).toFixed(1).padStart(5);
  log.subscribe((l) => {
    if (l.type === "step") console.log(`${at()} s   DID   ${l.acted.slice(0, 110)}`);
    else if (l.type === "helper") console.log(`${at()} s   plan  ${l.detail.slice(0, 130)} (${l.ms} ms)`);
  });
  const run = runLive({ runId, talk, helper: new CodeFirstHelper(), makeBrain: () => new OniBrain(), driver, log, signal: ac.signal });
  let said = "";
  for (const part of c.say.split("|")) {
    for (const w of part.trim().split(" ")) {
      said = `${said} ${w}`.trim();
      talk.hear(said);
      await Bun.sleep(1000 / WORDS_PER_S);
    }
    console.log(`${at()} s SAID    …${part.trim()}`);
    await Bun.sleep(700);
  }
  talk.hear(said, true);
  const ended = performance.now();
  const { task, totals } = await run;
  clearTimeout(cap);
  const after = Math.max(0, (performance.now() - ended) / 1000);
  await Bun.sleep(600);
  const win = (await windowsOf(driver, task.app))[0];
  const seen = win ? await driver.observe("Mint-3", win) : undefined;
  const text = seen ? `${seen.markdown ?? ""}\n${outline(seen, "").text}` : "";
  const ok = c.check(text, task.answer ?? "");
  console.log(`${ok ? "PASS" : "FAIL"} ${c.name}: finished ${after.toFixed(1)} s after the talking stopped, $${(totals.helperUsd + totals.decisionsUsd).toFixed(5)}, ${task.llmCalls.length} looks. ${task.status}: ${(task.answer ?? task.exception?.reason ?? "").slice(0, 120)}\n`);
}
// the tabs this test opened
await Bun.spawn(["osascript", "-e", 'tell application "Safari" to if it is running then close (every tab of every window whose URL contains "books.toscrape.com" or URL contains "the-internet.herokuapp.com")'], { stderr: "ignore" }).exited;
if (was) await Bun.spawn(["osascript", "-e", `tell application ${JSON.stringify(was)} to activate`]).exited;
process.exit(0);
