// The fair test: ~20 everyday jobs that send nothing and touch nobody's data (public practice pages, Calculator, a scratch
// document, a sandbox folder). Every job has an INDEPENDENT check in code, so "the agent said done" and "it is done" are
// counted apart. Jobs for different apps run side by side, one app's jobs one after another, as in a real run.
//   bun run src/jobs.ts [--only name,name] [--lane brave|safari|apps] [--label text] [--repeat n] [--routes file]
// Close the panel's own runs first (GET /api/state "busy": false): two engines on one app disturb each other.
import { mkdirSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { userIdle, windowsOf } from "./apps.ts";
import type { AxElement, Task } from "./contracts.ts";
import { JevBrain } from "./decide.ts";
import { CliDriver } from "./driver.ts";
import { makeHelper } from "./helpers.ts";
import { RunLogger } from "./logger.ts";
import { runCommand } from "./manager.ts";
import { Routes } from "./routes.ts";

const CAP_MS = 60_000; // a job still running after this is stopped and counts as failed
const driver = new CliDriver();
const SANDBOX = join(import.meta.dir, "..", "scratch", "jobs-finder");
const FILES = ["Lecture 3 slides.pdf", "Receipt Sept.pdf", "team photo.png", "logo.jpg", "notes.txt", "todo.txt"];
function resetSandbox() {
  rmSync(SANDBOX, { recursive: true, force: true });
  mkdirSync(SANDBOX, { recursive: true });
  for (const f of FILES) writeFileSync(join(SANDBOX, f), "dummy test file\n");
}

interface After { task: Task; answer: string; title: string; els: AxElement[]; text: string }
interface Job { name: string; app: string; goal: string; url?: string; before?: () => void; check: (a: After) => boolean | Promise<boolean> }
const on = (e?: AxElement) => /^(1|true|on|checked)$/i.test(String(e?.value ?? ""));
const has = (a: After, re: RegExp) => re.test(a.text);
const count = (a: After, re: RegExp, role = /./) => a.els.filter((e) => role.test(e.role) && re.test((e.label ?? "").trim())).length;
const field = (a: After, re: RegExp) => a.els.filter((e) => /TextField|TextArea|ComboBox/.test(e.role)).some((e) => re.test(e.value ?? ""));

const web = (app: string): Record<string, Job> => ({
  category: { name: "category", app, url: "https://books.toscrape.com", goal: "Open the Travel category and tell me how many results it has", check: (a) => /\b11\b/.test(a.answer) },
  price: { name: "price", app, url: "https://books.toscrape.com", goal: "Open the book 'Sharp Objects' and tell me its price", check: (a) => /47\.82/.test(a.answer) },
  add3: { name: "add 3", app, url: "https://the-internet.herokuapp.com/add_remove_elements/", goal: "Click 'Add Element' three times", check: (a) => count(a, /^delete$/i, /Button/) === 3 },
  tick: { name: "tick", app, url: "https://the-internet.herokuapp.com/checkboxes", goal: "Tick checkbox 1 and leave checkbox 2 ticked", check: (a) => { const b = a.els.filter((e) => e.role === "AXCheckBox" && !/go down/i.test(e.label ?? "")); return b.length === 2 && b.every(on); } },
  dropdown: { name: "dropdown", app, url: "https://the-internet.herokuapp.com/dropdown", goal: "Choose 'Option 2' in the dropdown", check: (a) => a.els.some((e) => e.role === "AXPopUpButton" && /option 2/i.test(e.value ?? "")) },
  todos: { name: "todos", app, url: "https://todomvc.com/examples/react/dist/", goal: "Add two todos: 'buy milk' and 'call the bank'", check: (a) => has(a, /buy milk/i) && has(a, /call the bank/i) && has(a, /\b2 items? left/i) },
  form: { name: "form", app, url: "https://httpbin.org/forms/post", goal: "Fill in the order form: customer name Alex Test, medium size, bacon topping. Do not submit it", check: (a) => field(a, /^Alex Test$/) && a.els.some((e) => e.role === "AXRadioButton" && /medium/i.test(e.label ?? "") && on(e)) && a.els.some((e) => e.role === "AXCheckBox" && /bacon/i.test(e.label ?? "") && on(e)) },
  link: { name: "link", app, url: "https://the-internet.herokuapp.com", goal: "Click the 'Key Presses' link", check: (a) => has(a, /You entered|Key presses are often used|following text input/i) },
  tag: { name: "tag", app, url: "https://quotes.toscrape.com", goal: "Go to the next page of quotes, then open the author page of the first quote and tell me where they were born", check: (a) => /United States/i.test(a.answer) && /Marilyn Monroe/i.test(a.text) && /Born:/i.test(a.text) },
  wiki: { name: "wiki", app, goal: "On Wikipedia, find out who the architect of the HSBC Building in Hong Kong is", check: (a) => /Foster/.test(a.answer) },
  hn: { name: "hn", app, url: "https://news.ycombinator.com", goal: "Open the 'ask' section and tell me the title of the first post", check: async (a) => {
    const ids = (await (await fetch("https://hacker-news.firebaseio.com/v0/askstories.json")).json()) as number[];
    const titles = await Promise.all(ids.slice(0, 6).map(async (i) => ((await (await fetch(`https://hacker-news.firebaseio.com/v0/item/${i}.json`)).json()) as any)?.title as string));
    const k = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "");
    return titles.some((t) => t && k(a.answer).includes(k(t).slice(0, 30)));
  } },
  mdn: { name: "mdn", app, url: "https://en.wikipedia.org", goal: "Search for 'Lion Rock' using the page's search box and open its article", check: (a) => /Lion Rock/i.test(a.title) },
});
const B = web("Brave Browser"), S = web("Safari");
const LANES: Record<string, Job[]> = {
  brave: [B.category!, B.add3!, B.todos!, B.form!, B.wiki!, B.dropdown!, B.mdn!],
  safari: [S.price!, S.link!, S.tick!, S.tag!, S.hn!],
  apps: [
    { name: "calc", app: "Calculator", goal: "Clear the calculator and compute 128 times 37", check: (a) => /4,?736/.test(a.answer) },
    { name: "calc square", app: "Calculator", goal: "Work out the square of 17", check: (a) => /\b289\b/.test(a.answer) },
    { name: "calc chain", app: "Calculator", goal: "Add 250 and 175, then subtract 80", check: (a) => /\b345\b/.test(a.answer) },
    { name: "packing", app: "TextEdit", goal: "Write a three item packing list for a weekend hiking trip", check: (a) => a.els.some((e) => e.role === "AXTextArea" && (e.value ?? "").split("\n").filter((l) => l.trim()).length >= 3) },
    { name: "sort", app: "Finder", url: SANDBOX, goal: "Organise the files in this folder into folders by type", before: resetSandbox, check: () => readdirSync(SANDBOX).filter((n) => !n.startsWith(".") && statSync(join(SANDBOX, n)).isFile()).length === 0 },
    { name: "macos", app: "System Settings", goal: "Open General, then About, and tell me the macOS version", check: async (a) => a.answer.includes((await new Response(Bun.spawn(["sw_vers", "-productVersion"]).stdout).text()).trim()) },
    { name: "word", app: "Dictionary", goal: "Look up 'serendipity' and tell me what it means", check: (a) => /chance|happy|accident|fortun/i.test(a.answer) },
    { name: "weather", app: "Weather", goal: "Show the weather in Reykjavik and tell me the temperature", check: (a) => /\d+\s*°/.test(a.answer) && !/Stockholm|Kista/i.test(a.answer) && has(a, /Reykjav/i) },
  ],
};

const arg = (n: string) => { const i = process.argv.indexOf(n); return i > 0 ? process.argv[i + 1] : undefined; };
const routes = arg("--routes") ? new Routes(arg("--routes")) : undefined; // a file of what worked before; left out, every job is planned anew
const only = arg("--only")?.split(","), lane = arg("--lane"), label = arg("--label") ?? "run", repeat = Number(arg("--repeat") ?? 1);

/** the browser tabs that exist, by id: whatever a job opened on its own site is closed again afterwards */
const osa = async (script: string) => {
  const p = Bun.spawn(["osascript", "-e", script], { stdout: "pipe", stderr: "ignore" });
  const t = setTimeout(() => p.kill(), 6000);
  const out = (await new Response(p.stdout).text()).trim();
  clearTimeout(t);
  return out;
};
const HOSTS = /toscrape\.com|herokuapp\.com|todomvc\.com|httpbin\.org|ycombinator\.com|wikipedia\.org/;
async function tabs(app: string): Promise<{ id: string; url: string }[]> {
  const key = app === "Safari" ? "index" : "id";
  const out = await osa(`set r to ""
if application ${JSON.stringify(app)} is running then
tell application ${JSON.stringify(app)}
repeat with w in windows
repeat with t in tabs of w
set r to r & (id of w) & "/" & (${key} of t) & " " & (URL of t) & linefeed
end repeat
end repeat
end tell
end if
return r`);
  return out.split("\n").filter(Boolean).map((l) => ({ id: l.split(" ")[0]!, url: l.slice(l.indexOf(" ") + 1) }));
}
async function closeNew(app: string, before: { id: string; url: string }[]) {
  const known = new Set(before.map((t) => (app === "Safari" ? `${t.id} ${t.url}` : t.id)));
  const fresh = (await tabs(app)).filter((t) => !known.has(app === "Safari" ? `${t.id} ${t.url}` : t.id) && HOSTS.test(t.url)).reverse();
  for (const t of fresh) {
    const [w, k] = t.id.split("/");
    await osa(app === "Safari" ? `tell application "Safari" to close tab ${k} of window id ${w}` : `tell application ${JSON.stringify(app)} to close (every tab of window id ${w} whose id is ${k})`);
  }
}

// Brave and freshly launched apps can come to the front: only while nobody is using the Mac (--here: run anyway)
if (!process.argv.includes("--here") && lane !== "safari" && (await userIdle()) < 120) {
  console.log("someone is using this Mac: only the Safari lane runs now (it stays in the background). --here runs everything");
  for (const k of Object.keys(LANES)) if (k !== "safari") LANES[k] = [];
}

const rows: any[] = [];
async function runJob(j: Job, agentOffset: number) {
  if (j.app !== "Safari" && !process.argv.includes("--here") && (await userIdle()) < 45) return console.log(`SKIP  ${j.name}: someone is using this Mac`);
  j.before?.();
  const browser = /Safari|Brave/.test(j.app);
  const before = browser ? await tabs(j.app) : [];
  const runId = `job-${label}-${j.name.replace(/\W+/g, "")}-${Date.now()}`;
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), CAP_MS);
  const t0 = performance.now();
  const res = await runCommand({
    runId, command: j.goal, brainKind: "jev", makeBrain: () => new JevBrain(), helper: makeHelper("jev"), driver,
    log: new RunLogger(runId), signal: ac.signal, routes, plannerMode: "jev", merge: false, agentOffset, plan: [{ app: j.app, goal: j.goal, ...(j.url ? { url: j.url } : {}) }],
  }).finally(() => clearTimeout(timer));
  const seconds = +((performance.now() - t0) / 1000).toFixed(1);
  const task = res.tasks[0]!;
  // the page a last click opened may still be loading: the check looks a second time before it says no
  const look = async () => {
  const win = (await windowsOf(driver, task.app).catch(() => [])).find((w) => w.windowId === task.windowId);
  const o = win ? await driver.observe("Mint-3", win).catch(() => undefined) : undefined;
  const els = o?.elements ?? [];
  const after: After = { task, answer: task.answer ?? "", title: win?.title ?? "", els, text: `${o?.markdown ?? ""}\n${els.map((e) => `${e.label ?? ""} ${e.value ?? ""}`).join("\n")}` };
  return { after, pass: await Promise.resolve(j.check(after)).catch(() => false) };
  };
  let { after, pass } = await look();
  if (!pass) { await Bun.sleep(1500); ({ after, pass } = await look()); }
  const said = task.status === "done";
  const row = { job: j.name, app: j.app, pass, said, seconds, usd: +(res.totals.decisionsUsd + res.totals.helperUsd).toFixed(5), steps: task.steps, decisions: task.counts.decisions, llm: task.llmCalls.length, answer: after.answer.slice(0, 80), why: (task.exception?.reason ?? "").slice(0, 130), runId };
  rows.push(row);
  console.log(`${pass ? "PASS" : "FAIL"}${pass === said ? " " : "!"} ${j.name.padEnd(12)} ${String(seconds).padStart(5)} s  $${row.usd.toFixed(5)}  steps ${String(row.steps).padStart(2)}  jev×${row.decisions} LLM×${row.llm}  ${row.answer || row.why}`.slice(0, 210));
  if (browser) await closeNew(j.app, before).catch(() => {});
}

await Promise.all(Object.entries(LANES).filter(([n]) => !lane || n === lane).map(async ([name, jobs]) => {
  for (let i = 0; i < repeat; i++) for (const j of jobs) if (!only || only.includes(j.name)) await runJob(j, Object.keys(LANES).indexOf(name) * 3).catch((e) => console.log(`ERROR ${j.name}: ${String(e?.message ?? e).slice(0, 160)}`));
}));
const s = rows.map((r) => r.seconds).sort((a, b) => a - b);
const usd = rows.reduce((a, r) => a + r.usd, 0);
console.log(`\n${label}: ${rows.filter((r) => r.pass).length}/${rows.length} really done | said done but was not: ${rows.filter((r) => r.said && !r.pass).length} | done but said failed: ${rows.filter((r) => !r.said && r.pass).length} | typical ${s[Math.floor(s.length / 2)]} s, slowest ${s.at(-1)} s | $${(usd / Math.max(1, rows.length)).toFixed(5)} a job`);
const out = join(import.meta.dir, "..", "runs", `jobs-${label}-${Date.now()}.json`);
writeFileSync(out, JSON.stringify(rows, null, 1));
console.log(`saved ${out}`);
process.exit(0);
