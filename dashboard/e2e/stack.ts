// Starts the demo stack (invented data, a scripted engine, the real backend) and a Chrome to look at it with.
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { createServer } from "node:net";
import path from "node:path";
import { chromium, type Browser, type Page } from "playwright-core";
import { afterAll, beforeAll } from "vitest";

const ROOT = path.resolve(import.meta.dirname, "../..");
const python = process.env.ONI_PYTHON ?? [path.join(ROOT, ".venv/bin/python")].find(existsSync) ?? "python3";

const free = (port: number) => new Promise<boolean>((resolve) => {
  const s = createServer();
  s.once("error", () => resolve(false));
  s.listen(port, "127.0.0.1", () => s.close(() => resolve(true)));
});
/** A stack uses its port and the next one. Every worker looks in a range of its own, so two can never pick the same. */
async function freePort(): Promise<number> {
  for (let at = 21_000 + (Number(process.env.VITEST_POOL_ID ?? 0) % 100) * 200 + Math.floor(Math.random() * 60) * 2; ; at += 2) if (await free(at) && await free(at + 1)) return at;
}

/** The tests have a build of their own. The everyday one calls the real Oni on its fixed port, and a test types messages and presses Send. */
function ownBuild(): void {
  const assets = path.join(ROOT, "dashboard/dist-test/assets");
  if (!existsSync(assets)) throw new Error("There is no test build. Start the browser tests with: npm run test:browser");
  if (readdirSync(assets).some((f) => f.endsWith(".js") && /127\.0\.0\.1:8765/.test(readFileSync(path.join(assets, f), "utf8")))) throw new Error("dist-test would talk to the real Oni. Start the browser tests with: npm run test:browser");
}

export interface Stack { url: string; port: number; stop: () => Promise<void> }

export async function startStack(scenario = "normal", port?: number): Promise<Stack> {
  ownBuild();
  const at = port ?? (await freePort());
  const child: ChildProcess = spawn(python, ["scripts/demo_stack.py", "--port", String(at), "--scenario", scenario, "--dashboard", "dashboard/dist-test"], { cwd: ROOT, env: { ...process.env, PYTHONPATH: path.join(ROOT, "src") }, stdio: ["ignore", "pipe", "pipe"] });
  let said = "";
  for (const s of [child.stdout, child.stderr]) s?.on("data", (d: Buffer) => { said = (said + d.toString()).slice(-4000); });
  const url = `http://127.0.0.1:${at}/`;
  for (let i = 0; ; i++) {
    if (child.exitCode !== null || i > 200) { child.kill(); throw new Error(`the demo stack did not start\n${said}`); }
    if (await fetch(`${url}health`).then((r) => r.ok || r.status === 503, () => false)) break;
    await new Promise((r) => setTimeout(r, 200));
  }
  return { url, port: at, stop: () => new Promise((done) => { child.once("exit", () => done()); // The page still holds its event feed open: the second signal stops waiting for it, so the stack can clean up after itself.
    child.kill("SIGINT"); setTimeout(() => child.kill("SIGINT"), 800).unref(); setTimeout(() => child.kill("SIGKILL"), 8000).unref(); }) };
}

/** A Chrome for the tests of one file. */
export function useChrome() {
  let browser: Browser;
  // GitHub's machine has no graphics hardware, and drawing the city would take all of its time. It gets Oni's flat map.
  beforeAll(async () => { browser = await chromium.launch({ channel: "chrome", args: process.env.CI ? ["--disable-3d-apis"] : [] }); });
  afterAll(async () => { await browser?.close(); });
  return { chrome: () => browser };
}

/** The same, and a demo stack that only this file talks to. */
export function useStack(scenario?: string) {
  let stack: Stack;
  const { chrome } = useChrome();
  beforeAll(async () => { stack = await startStack(scenario); });
  afterAll(async () => { await stack?.stop(); });
  return { chrome, stack: () => stack };
}

/** A new visitor, and everything their console complained about. */
export async function visit(browser: Browser, url: string, size = { width: 1440, height: 900 }): Promise<{ page: Page; errors: string[] }> {
  const context = await browser.newContext({ viewport: size });
  const page = await context.newPage(), errors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error" && !(process.env.CI && /WebGL/.test(m.text()))) errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url);
  return { page, errors };
}

// ---- what the tests look at and do ----
export const PLACES = ["calendar", "board", "journal", "background", "automations", "media", "cost"];
export const box = (page: Page) => page.getByRole("textbox", { name: "Message Oni" });
export const say = async (page: Page, text: string) => { await box(page).fill(text); await box(page).press("Enter"); };
export const line = (page: Page, text: string) => page.getByTestId("user-line").filter({ hasText: text });
/** Everything Oni did for the last message: its steps, words and questions. */
export const turn = (page: Page) => page.locator(".turn").last();
export const settled = (page: Page) => page.getByTestId("reply").last();
/** One Space on its own. */
export const openSpace = async (page: Page, name: string) => {
  await settled(page).waitFor();
  await page.keyboard.press("Meta+k");
  await page.getByRole("combobox").fill(name);
  await page.getByRole("option", { name }).first().click();
  await page.getByRole("region", { name: `Conversation in ${name}` }).waitFor();
};
