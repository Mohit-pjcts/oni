// Starts Stage: the panel and local API on PORT (default 3000, or the next free port when PORT isn't set explicitly),
// and the overlay (Onstage's voice and drawings, Backstage's agent widgets).
import { Searches, useSearches } from "./searches.ts";
import { randomBytes } from "node:crypto";
import { appendFileSync, renameSync, chmodSync, existsSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { startPanel } from "./server.ts";
import { writeExtension } from "./windows.ts";

/**
 * where this launch tells its clients (Oni, the overlay) how to reach it: {port, token, pid}, readable by this user only.
 * The token is new every launch: every API route and the overlay socket require it, so another local process or a
 * sandboxed app can't start agents or get the screen described through Stage. Override with STAGE_SERVER_FILE.
 */
export const SERVER_FILE = process.env.STAGE_SERVER_FILE ?? join(homedir(), "Library", "Application Support", "Stage", "server.json");

const token = randomBytes(24).toString("base64url");
const explicitPort = process.env.PORT !== undefined;
const first = Number(process.env.PORT ?? 3000);
let server: ReturnType<typeof startPanel> | undefined;
// with PORT set, that port or nothing: a silent move to another port would leave whoever was told PORT looking at a
// dead (or someone else's) port
for (let port = first; port < (explicitPort ? first + 1 : first + 10) && !server; port++) {
  try {
    server = startPanel(port, token);
  } catch (e: any) {
    if (e?.code !== "EADDRINUSE") throw e;
    console.log(`port ${port} is in use${explicitPort ? "" : `, trying ${port + 1}…`}`);
  }
}
if (!server) {
  console.error(explicitPort
    ? `port ${first} is taken: stop whatever is using it (lsof -iTCP:${first} -sTCP:LISTEN) or pick another PORT`
    : `no free port between ${first} and ${first + 9}: stop the other Stage (pkill -f "src/main.ts") or set PORT`);
  process.exit(1);
}

mkdirSync(dirname(SERVER_FILE), { recursive: true, mode: 0o700 });
writeFileSync(SERVER_FILE, JSON.stringify({ port: server.port, token, pid: process.pid }), { mode: 0o600 });
chmodSync(SERVER_FILE, 0o600); // an older file keeps its old mode on overwrite
const panel = server;
let leaving = false;
/** everything Stage started goes with it: the overlay with its microphone, and Cua's helper when Stage's start brought that up */
const cleanUp = () => {
  if (leaving) return;
  leaving = true;
  panel.quitOverlays();
  try { rmSync(SERVER_FILE, { force: true }); } catch { /* gone */ }
  const cua = Number(process.env.STAGE_STARTED_CUA);
  if (cua > 1) try { process.kill(cua, "SIGTERM"); } catch { /* gone */ }
  setTimeout(() => process.exit(0), 150); // the overlay's message has to leave first
};
process.on("SIGINT", cleanUp);
process.on("SIGTERM", cleanUp);
// started by Oni: when Oni is gone, even by a crash, so is Stage
const oni = Number(process.env.ONI_PARENT_PID);
if (oni > 1) setInterval(() => { try { process.kill(oni, 0); } catch (e: any) { if (e?.code === "ESRCH") cleanUp(); } }, 1000);

console.log(`Stage panel  http://127.0.0.1:${server.port}/?token=${token}`);
console.log(`Stage server file: ${SERVER_FILE}`);
console.log(`Browser extension: ${writeExtension(server.port!, token)}`);
useSearches(new Searches()); // how sites are searched by address, learned from jobs that worked
// What Stage says goes to a file from here on (after the address above, which holds the token). Only the last start and the one before are kept
if (process.env.ONI_PARENT_PID) {
  const file = join(dirname(SERVER_FILE), "stage.log");
  try { if (existsSync(file)) renameSync(file, `${file}.1`); } catch { /* a new one is begun */ }
  let room = 5_000_000;
  console.log = (...said: unknown[]) => {
    const line = `${new Date().toISOString().slice(11, 23)} ${said.map((x) => (typeof x === "string" ? x : Bun.inspect(x))).join(" ")}\n`;
    if ((room -= line.length) > 0) try { appendFileSync(file, line, { mode: 0o600 }); } catch { /* no log is no reason to stop */ }
  };
}
// the overlay reads the token from SERVER_FILE itself (never from its arguments, which other processes can see)
const overlay = join(import.meta.dir, "..", "overlay", "build", "Stage Overlay.app");
if (process.env.OVERLAY !== "off" && existsSync(overlay)) {
  // one that is only just quitting (Stage was restarted) swallows the first "open"
  void (async () => {
    for (let i = 0; i < 5 && !leaving && !panel.overlays(); i++) {
      Bun.spawn(["open", "-g", overlay, "--args", "--port", String(panel.port)]);
      for (let t = 0; t < 40 && !panel.overlays(); t++) await Bun.sleep(100);
    }
  })();
  console.log("Onstage: hold Control + Option to talk, tap it to type (overlay in the menu bar)");
} else if (!existsSync(overlay)) console.log("Onstage and the agent widgets need the overlay: build it once with  bash scripts/build-overlay.sh");
console.log(`TypeSafe key ${process.env.TYPESAFE_API_KEY ? "set" : "MISSING"} · Anthropic key ${process.env.ANTHROPIC_API_KEY ? "set" : "MISSING"}`);
