// Starts the demo stack (invented data, a scripted engine, the real backend) and a Chrome to look at it with.
import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import path from "node:path";
import { chromium, type Browser, type Page } from "playwright-core";

const ROOT = path.resolve(import.meta.dirname, "../..");
const python = process.env.ONI_PYTHON ?? [path.join(ROOT, ".venv/bin/python")].find(existsSync) ?? "python3";

const freePort = () => new Promise<number>((resolve, reject) => {
  const s = createServer();
  s.once("error", reject);
  s.listen(0, "127.0.0.1", () => { const { port } = s.address() as { port: number }; s.close(() => resolve(port)); });
});

export interface Stack { url: string; port: number; stop: () => Promise<void> }

export async function startStack(scenario = "normal", port?: number): Promise<Stack> {
  if (!existsSync(path.join(ROOT, "dashboard/dist/index.html"))) execFileSync("npm", ["run", "build:served"], { cwd: path.join(ROOT, "dashboard"), stdio: "inherit" });
  const at = port ?? (await freePort());
  const child: ChildProcess = spawn(python, ["scripts/demo_stack.py", "--port", String(at), "--scenario", scenario, "--dashboard", "dashboard/dist"], { cwd: ROOT, env: { ...process.env, PYTHONPATH: path.join(ROOT, "src") }, stdio: ["ignore", "pipe", "pipe"] });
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

export const openChrome = (): Promise<Browser> => chromium.launch({ channel: "chrome" });

/** A new visitor, and everything their console complained about. */
export async function visit(browser: Browser, url: string, size = { width: 1440, height: 900 }): Promise<{ page: Page; errors: string[] }> {
  const context = await browser.newContext({ viewport: size });
  const page = await context.newPage(), errors: string[] = [];
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(url);
  return { page, errors };
}
