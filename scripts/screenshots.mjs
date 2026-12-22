// Photograph every dashboard tab in a real browser (three sizes, light and dark) and report what went wrong per shot:
// console errors, failed requests, horizontal overflow, content cut off at an edge, and whether the graphs drew.
//
//   node scripts/screenshots.mjs --out /tmp/shots                             starts scripts/demo_stack.py itself
//   node scripts/screenshots.mjs --out /tmp/shots --scenario busy --dashboard some/dist
//   node scripts/screenshots.mjs --out /tmp/shots --url http://127.0.0.1:8890  uses a stack that is already running
//   ... --tabs chat,board --sizes 390x844 --themes dark                        a subset
//
// Writes <size>-<theme>-<tab>.png, a film of the first four seconds and report.json. Exits 1 when a page or graph did not
// become ready (a blank graph is expected in the empty and offline scenarios).
//
// Needs Playwright, which is deliberately not a dependency of this repo. It is looked for in $ONI_PLAYWRIGHT (a folder
// holding node_modules), then the npx cache. To get it: npm i --prefix <folder> playwright-core
// Every run uses new browser contexts, so no profile, cookie or saved layout is involved.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import path from "node:path";
import { parseArgs } from "node:util";

const REPO = path.resolve(import.meta.dirname, "..");
const TABS = {  // tab -> the name its navigation control goes by
  chat: /^(chat|stream|oni)$/i, journal: /^journal$/i, cost: /^(cost|usage)$/i, board: /^board$/i, calendar: /^calendar$/i,
  automations: /^automations$/i, background: /^(brief & alerts|brief and alerts|background)$/i, media: /^media$/i,
};
const { values: args } = parseArgs({ options: {
  out: { type: "string" }, url: { type: "string" }, scenario: { type: "string", default: "normal" }, dashboard: { type: "string" },
  port: { type: "string", default: "8896" }, tabs: { type: "string", default: Object.keys(TABS).join() },
  sizes: { type: "string", default: "1440x900,1024x768,390x844" }, themes: { type: "string", default: "light,dark" },
} });
if (!args.out) throw new Error("--out <folder> is required");
mkdirSync(args.out, { recursive: true });

function playwright() {
  const cache = path.join(homedir(), ".npm/_npx");
  const places = [process.env.ONI_PLAYWRIGHT, ...(existsSync(cache) ? readdirSync(cache).map((d) => path.join(cache, d)) : [])].filter(Boolean);
  for (const place of places) {
    try { return createRequire(path.join(place, "x.js"))("playwright-core"); } catch { /* not here */ }
  }
  throw new Error("Playwright not found. Run: npm i --prefix <folder> playwright-core, then set ONI_PLAYWRIGHT=<folder>");
}

async function startStack() {
  if (args.url) return { url: args.url, stop() {} };
  const flags = ["scripts/demo_stack.py", "--port", args.port, "--scenario", args.scenario, ...(args.dashboard ? ["--dashboard", path.resolve(args.dashboard)] : [])];
  const child = spawn(path.join(REPO, ".venv/bin/python"), flags, { cwd: REPO, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((ok, no) => {
    child.stdout.on("data", (d) => String(d).includes("demo stack up") && ok());
    child.on("exit", (code) => no(new Error(`the demo stack exited with ${code}`)));
  });
  return { url: `http://127.0.0.1:${args.port}`, stop: () => child.kill("SIGINT") };
}

// Runs in the page before any of its code: notes when each canvas is drawn to, whichever API draws. "Drawn" and "at rest"
// then need no knowledge of the graph component.
function watchCanvases() {
  const seen = new Map();
  window.__canvases = seen;
  const note = (canvas) => {
    const c = seen.get(canvas) ?? { first: performance.now(), draws: 0 };
    seen.set(canvas, { ...c, last: performance.now(), draws: c.draws + 1 });
  };
  const wrap = (type, names, canvasOf) => {
    for (const name of names) {
      const original = type?.prototype?.[name];
      if (original) type.prototype[name] = function (...a) { note(canvasOf(this)); return original.apply(this, a); };
    }
  };
  const draws = ["drawElements", "drawArrays", "drawElementsInstanced", "drawArraysInstanced"];
  wrap(window.WebGL2RenderingContext, draws, (gl) => gl.canvas);
  wrap(window.WebGLRenderingContext, draws, (gl) => gl.canvas);
  wrap(window.CanvasRenderingContext2D, ["stroke", "fill", "fillText"], (c) => c.canvas);
  wrap(window.GPUCanvasContext, ["getCurrentTexture"], (c) => c.canvas);
}

const graphs = (page) => page.evaluate(() => [...document.querySelectorAll("canvas")].filter((c) => c.clientWidth > 80 && c.clientHeight > 80).map((c) => {
  const w = window.__canvases.get(c);
  return { pane: c.closest("[data-testid],[aria-label]")?.getAttribute("data-testid") ?? c.closest("[aria-label]")?.getAttribute("aria-label") ?? "canvas",
           width: c.clientWidth, height: c.clientHeight, first_draw_ms: w ? Math.round(w.first) : null, draws: w?.draws ?? 0,
           rested_ms: w ? Math.round(performance.now() - w.last) : null };
}));

const until = async (ms, test) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await test()) return true; await new Promise((r) => setTimeout(r, 100)); }
  return false;
};

/** Content is in, fonts and pictures are loaded, nothing says "Loading", and every graph has drawn and come to rest. */
async function ready(page, tab, state) {
  await page.waitForLoadState("load");
  const settled = await until(15_000, async () => state.open === 0 && Date.now() - state.quietSince > 350 && page.evaluate(() =>
    document.fonts.status === "loaded" && !document.querySelector('[aria-busy="true"]') && !/^\s*loading/im.test(document.body.innerText)
    && [...document.images].every((i) => i.complete || i.loading === "lazy")));
  let drawn = [];
  // On chat, wait for the graphs to exist. Where the layout shows none (a phone, say), 6 s without a canvas is the answer.
  if (tab === "chat" && !blankIsFine) await until(6_000, async () => (drawn = await graphs(page)).length >= 2 && drawn.every((g) => g.draws > 0));
  const resting = await until(12_000, async () => (drawn = await graphs(page)).every((g) => (g.draws || blankIsFine) && g.rested_ms !== null ? g.rested_ms > 500 : blankIsFine));  // a busy graph never rests
  await page.waitForTimeout(700);  // entrance animations
  return { settled, resting, graphs: drawn };
}

/** What the eye would call broken: sideways scrolling, and visible content past an edge with nothing to scroll it by. */
const layout = (page) => page.evaluate(() => {
  const vw = window.innerWidth, vh = window.innerHeight, doc = document.scrollingElement;
  const name = (el) => `${el.tagName.toLowerCase()}${el.dataset.testid ? `[${el.dataset.testid}]` : ""} "${(el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 40)}"`;
  const scrolls = (el, axis) => { for (let p = el.parentElement; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p)[`overflow${axis}`])) return true; return false; };
  const cut = { right: [], bottom: [] };
  for (const el of document.querySelectorAll("button, a, input, select, textarea, p, h1, h2, h3, li, td, label, code")) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    if (r.right > vw + 1 && !scrolls(el, "X")) cut.right.push(name(el));
    if (r.bottom > vh + 1 && !scrolls(el, "Y") && doc.scrollHeight <= vh + 1) cut.bottom.push(name(el));
  }
  const panes = [...document.querySelectorAll("*")].filter((el) => el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 40 && /auto|scroll/.test(getComputedStyle(el).overflowX));
  return { page_overflow_px: Math.max(0, doc.scrollWidth - vw), cut_off_right: cut.right.slice(0, 8), cut_off_bottom: cut.bottom.slice(0, 8),
           sideways_scrollers: panes.slice(0, 6).map((el) => ({ el: name(el), hidden_px: el.scrollWidth - el.clientWidth })) };
});

/** The control that opens a tab, wherever this layout keeps it (behind a menu on a phone, perhaps). */
async function goTo(page, tab) {
  const control = page.getByTestId(`nav-rail-${tab}`).or(page.getByRole("button", { name: TABS[tab] })).or(page.getByRole("link", { name: TABS[tab] })).or(page.getByRole("tab", { name: TABS[tab] })).or(page.getByRole("menuitem", { name: TABS[tab] }));
  const visible = async () => { for (const c of await control.all()) if (await c.isVisible()) return c; return null; };
  let target = await visible();
  if (!target) {
    await page.getByRole("button", { name: /^(more|menu|views|open navigation)/i }).first().click({ timeout: 2000 });
    target = await visible();
  }
  if (!target) throw new Error(`no control opens "${tab}"`);
  await target.click({ timeout: 5000 });
  await page.mouse.move(await page.evaluate(() => window.innerWidth / 2), 2);  // off the button, so no tooltip is in the picture
}

async function open(browser, url, size, theme) {
  const [width, height] = size.split("x").map(Number);
  const phone = width < 600;
  const context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 2, colorScheme: theme, isMobile: phone, hasTouch: phone });
  await context.addInitScript(watchCanvases);
  await context.addInitScript((t) => { try { localStorage.setItem("pa-theme", t); } catch { /* storage is off */ } }, theme);
  const page = await context.newPage();
  const state = { open: 0, quietSince: Date.now(), console: [], failed: [], loads: [] };
  const live = (r) => /\/(live|events)$/.test(new URL(r.url()).pathname);  // event streams never finish
  const done = (r) => { if (!live(r)) { state.open = Math.max(0, state.open - 1); state.quietSince = Date.now(); } };
  page.on("request", (r) => { if (!live(r)) state.open++; });
  page.on("requestfinished", (r) => { done(r); state.loads.push(r); });
  page.on("requestfailed", (r) => { done(r); if (!live(r)) state.failed.push(`${r.method()} ${new URL(r.url()).pathname}: ${r.failure()?.errorText}`); });
  page.on("response", (r) => { if (r.status() >= 400) state.failed.push(`${r.request().method()} ${new URL(r.url()).pathname}: ${r.status()}`); });
  page.on("console", (m) => { if (m.type() === "error" || m.type() === "warning") state.console.push(`${m.type()}: ${m.text().slice(0, 300)}`); });
  page.on("pageerror", (e) => state.console.push(`uncaught: ${e.message.slice(0, 300)}`));
  await page.goto(url, { waitUntil: "commit" });
  return { context, page, state };
}

/** Cold first visits, alone so their timings mean something: one undisturbed for the numbers, one filmed for the eye. */
async function firstOpen(browser, url) {
  const { context, page, state } = await open(browser, url, "1440x900", "dark");
  const { graphs: drawn } = await ready(page, "chat", state);
  const loaded = {};
  for (const r of state.loads) {
    const kind = { script: "js", stylesheet: "css", font: "font", image: "image", media: "media" }[r.resourceType()];
    const res = kind && (await r.response());
    if (!res) continue;
    const s = (loaded[kind] ??= { files: 0, bytes: 0, transferred: 0 });
    s.files++; s.bytes += (await res.body().catch(() => Buffer.alloc(0))).length; s.transferred += (await r.sizes()).responseBodySize;
  }
  const facts = await page.evaluate(() => {
    const gl = document.createElement("canvas").getContext("webgl"), x = gl?.getExtension("WEBGL_debug_renderer_info");
    return { paint_ms: Object.fromEntries(performance.getEntriesByType("paint").map((p) => [p.name, Math.round(p.startTime)])),
             renderer: gl ? gl.getParameter(x ? x.UNMASKED_RENDERER_WEBGL : gl.RENDERER) : null };
  });
  await context.close();

  const filmed = await open(browser, "about:blank", "1440x900", "dark"), film = [];
  const cdp = await filmed.context.newCDPSession(filmed.page);
  let start = 0;
  cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
    void cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
    const ms = Math.round(metadata.timestamp * 1000 - start), last = film.at(-1);
    if (!start || ms < 0 || (last && ms - last.ms < 90)) return;  // about ten frames a second is enough
    const file = `first-open-${String(ms).padStart(4, "0")}ms.jpg`;
    writeFileSync(path.join(args.out, file), Buffer.from(data, "base64"));
    film.push({ ms, file });
  });
  await cdp.send("Page.startScreencast", { format: "jpeg", quality: 80 });
  start = Date.now();
  await filmed.page.goto(url, { waitUntil: "commit" });
  await filmed.page.waitForTimeout(4000);
  await filmed.context.close();
  return { ...facts, graphs: drawn, loaded, film };
}

async function photograph(browser, url, size, theme, tabs) {
  const { context, page, state } = await open(browser, url, size, theme);
  const shots = [];
  await ready(page, "chat", state);
  for (const tab of tabs) {
    const mark = { console: state.console.length, failed: state.failed.length }, shot = { size, theme, tab, file: `${size}-${theme}-${tab}.png` };
    try {
      if (tab !== "chat" || shots.length) await goTo(page, tab);
      Object.assign(shot, await ready(page, tab, state), await layout(page));
      await page.screenshot({ path: path.join(args.out, shot.file) });
    } catch (e) { shot.error = e.message.split("\n")[0]; }
    // Whatever happened while the page first loaded belongs to the first tab.
    const from = shots.length ? mark : { console: 0, failed: 0 };
    shots.push({ ...shot, console: state.console.slice(from.console), failed_requests: state.failed.slice(from.failed) });
  }
  await context.close();
  return shots;
}

const blankIsFine = ["empty", "offline"].includes(args.scenario);
const { chromium } = playwright();
const stack = await startStack();
let failed = 0;
try {
  const browser = await chromium.launch({ channel: "chromium", args: ["--hide-scrollbars=false"] });  // the full browser, not the cut-down headless shell
  const first = await firstOpen(browser, stack.url);
  const runs = args.sizes.split(",").flatMap((s) => args.themes.split(",").map((t) => [s, t]));
  const shots = (await Promise.all(runs.map(([s, t]) => photograph(browser, stack.url, s, t, args.tabs.split(","))))).flat();
  writeFileSync(path.join(args.out, "report.json"), JSON.stringify({ taken_at: new Date().toISOString(), browser: browser.version(), scenario: args.url ? null : args.scenario, first_open: first, shots }, null, 2));
  await browser.close();
  for (const s of shots) {
    const bad = [s.error, s.settled === false && "never settled", !blankIsFine && s.graphs?.some((g) => !g.draws) && "a graph never drew"].filter(Boolean);
    failed += bad.length ? 1 : 0;
    const notes = [...bad, s.console.length && `${s.console.length} console`, s.failed_requests.length && `${s.failed_requests.length} failed requests`,
                   s.page_overflow_px && `${s.page_overflow_px}px overflow`, s.cut_off_right?.length && `${s.cut_off_right.length} cut off right`, s.cut_off_bottom?.length && `${s.cut_off_bottom.length} cut off below`].filter(Boolean);
    console.log(`${s.file.padEnd(38)} ${notes.join(", ") || "ok"}`);
  }
} finally { stack.stop(); }
process.exitCode = failed ? 1 : 0;
