// Make the pictures in docs/img from the demo stack: invented data, no account, nothing is sent.
//
//   (cd dashboard && npm ci && npm run build:served)
//   node scripts/readme_images.mjs
//
// asks-light.png and asks-dark.png: Oni waits for a click before it emails somebody. city.png: the whole city.
// social-preview.png: what a link to the repository shows. Needs Chrome, ffmpeg and .venv.
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";

const REPO = path.resolve(import.meta.dirname, "..");
const OUT = path.join(REPO, "docs/img");
const PORT = process.env.PORT ?? "8896";
const MESSAGE = "Email Ines: yes to the Alfama flat, can you book it today?";
const { chromium } = createRequire(path.join(REPO, "dashboard/x.js"))("playwright-core");
const work = mkdtempSync(path.join(tmpdir(), "oni-img-"));
mkdirSync(OUT, { recursive: true });

/** 256 colours are plenty for paper and stone, and a third of the size. */
const save = (name) => execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-i", path.join(work, name),
  "-vf", "split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=sierra2_4a", path.join(OUT, name)]);

async function startStack() {
  const child = spawn(process.env.ONI_PYTHON ?? path.join(REPO, ".venv/bin/python"), ["scripts/demo_stack.py", "--port", PORT], { cwd: REPO, env: { ...process.env, PYTHONPATH: path.join(REPO, "src") }, stdio: ["ignore", "pipe", "inherit"] });
  await new Promise((ok, no) => {
    child.stdout.on("data", (d) => String(d).includes("demo stack up") && ok());
    child.on("exit", (code) => no(new Error(`the demo stack exited with ${code}`)));
  });
  return child;
}

async function open(browser, theme) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, colorScheme: theme });
  await context.addInitScript((t) => localStorage.setItem("pa-theme", t), theme);
  const page = await context.newPage();
  await page.goto(`http://127.0.0.1:${PORT}/`);
  await page.getByTestId("reply").last().waitFor();
  await page.waitForTimeout(2500);  // the city has drawn
  return page;
}

const shoot = async (page, name, options = {}) => { await page.screenshot({ path: path.join(work, name), ...options }); save(name); };

async function asks(browser, theme) {
  const page = await open(browser, theme);
  const box = page.getByRole("textbox", { name: "Message Oni" });
  await box.fill(MESSAGE);
  await box.press("Enter");
  const card = page.getByTestId("inline-approval").last();
  await card.waitFor({ timeout: 30_000 });
  await page.waitForTimeout(2500);  // the city has followed Oni there
  await shoot(page, `asks-${theme}.png`);
  await card.getByRole("button").last().click();  // "Don't send": the next picture starts from a quiet page
  await page.waitForTimeout(3000);
  await page.context().close();
}

async function social(browser) {
  const font = readFileSync(path.join(REPO, "dashboard/src/assets/fonts/commissioner-latin-full-normal.woff2")).toString("base64");
  const map = readFileSync(path.join(work, "map.png")).toString("base64");
  const page = await browser.newPage({ viewport: { width: 1280, height: 640 } });
  await page.setContent(`<style>
    @font-face { font-family: C; src: url(data:font/woff2;base64,${font}); font-weight: 100 900; }
    body { margin: 0; height: 640px; background: #f4f1ea; color: #24231f; font-family: C; position: relative; overflow: hidden }
    img { position: absolute; right: -8px; top: 0; height: 640px }
    div { position: absolute; left: 72px; top: 176px; width: 520px }
    h1 { font-size: 128px; line-height: 1; margin: 0 0 28px; font-weight: 750; letter-spacing: -0.02em }
    p { font-size: 36px; line-height: 1.3; margin: 0; font-weight: 450; text-wrap: balance }
  </style><img src="data:image/png;base64,${map}"><div><h1>Oni</h1><p>A personal assistant that runs on your Mac, remembers in notes, and asks before it sends an email.</p></div>`);
  await page.evaluate(() => document.fonts.ready);
  await page.waitForTimeout(300);
  await shoot(page, "social-preview.png");
}

const stack = await startStack();
try {
  const browser = await chromium.launch({ channel: "chrome", args: ["--hide-scrollbars", "--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist"] });
  const page = await open(browser, "light");
  await shoot(page, "city.png");
  await page.screenshot({ path: path.join(work, "map.png"), clip: { x: 0, y: 120, width: 660, height: 690 } });
  await page.context().close();
  await social(browser);
  await asks(browser, "light");
  await asks(browser, "dark");
  await browser.close();
} finally {
  stack.kill("SIGINT");
  setTimeout(() => stack.kill("SIGINT"), 800).unref();
  rmSync(work, { recursive: true, force: true });
}
for (const f of readdirSync(OUT)) console.log(f, Math.round(statSync(path.join(OUT, f)).size / 1024), "kB");
