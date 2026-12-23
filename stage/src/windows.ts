// Oni's own browser windows. Every web job works in a window of its own, behind the user's, and never in their tabs. A window
// belongs to one chat: its next jobs go on in it, and it is closed once that chat is done with it. No browser ever comes to
// the front for this. Chromium activates itself whenever a window or a tab is made, except through an extension (extension/), so
// Brave and Chrome need that. Safari does not, but behind a full-screen app its new window cannot be read.
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { checkUrl, isInFront, windowsOf } from "./apps.ts";
import type { AppInfo, Driver, WindowRef } from "./contracts.ts";

const CHROMIUM = /chrome|brave|edge|chromium|vivaldi/i;
export const hasOwnWindow = (app: string) => app === "Safari" || CHROMIUM.test(app);
const MINUTE = 60_000;
const VERSION: string = JSON.parse(readFileSync(join(import.meta.dir, "..", "extension", "manifest.json"), "utf8")).version;
/** how long a window stays: after the chat's turn ended (a follow-up may need it), after a job that did not work out (a login
 * the user has to do), and when nobody says that the chat is done (a job by voice, or Oni went away) */
export const STAYS = { done: 2 * MINUTE, failed: 15 * MINUTE, unknown: 10 * MINUTE };
export class NoExtension extends Error {
  constructor(app: string) { super(`${app} would come to the front to open a page: Oni's browser extension is not connected in it. The user adds it once (docs/ONI-GUIDE.md, section 9)`); }
}
export const WINDOWS_FILE = join(homedir(), "Library", "Application Support", "Stage", "windows.json");

/** the extension's end of the line */
export interface Socket { send(text: string): unknown }

/** the browsers whose extension is connected, by the app's name */
export class Extensions {
  private readonly sockets = new Map<string, Socket>();
  private readonly waiting = new Map<number, (answer: any) => void>();
  private last = 0;

  hear(socket: Socket, raw: string): string | undefined {
    let m: any;
    try { m = JSON.parse(raw); } catch { return undefined; }
    if (Array.isArray(m.hello)) {
      const name = ["Brave", "Google Chrome", "Microsoft Edge", "Vivaldi"].find((b) => m.hello.includes(b)) ?? "Chromium";
      const app = name === "Brave" ? "Brave Browser" : name;
      this.sockets.set(app, socket);
      if (m.version && m.version !== VERSION) void this.ask(app, "update", {}).catch(() => undefined);
      return app;
    }
    this.waiting.get(m.id)?.(m);
    return undefined;
  }
  gone(socket: Socket): void { for (const [app, s] of this.sockets) if (s === socket) this.sockets.delete(app); }
  has(app: string): boolean { return this.sockets.has(app); }
  ping(): void { for (const s of this.sockets.values()) s.send('{"do":"ping"}'); }
  async ask(app: string, what: string, args: Record<string, unknown>): Promise<any> {
    const id = ++this.last;
    const answer = await new Promise<any>((resolve) => {
      const late = setTimeout(() => resolve({ error: "the browser extension did not answer" }), 5000);
      this.waiting.set(id, (m) => { clearTimeout(late); resolve(m); });
      this.sockets.get(app)!.send(JSON.stringify({ id, do: what, ...args }));
    }).finally(() => this.waiting.delete(id));
    if (answer.error) throw new Error(String(answer.error));
    return answer;
  }
}

interface Own {
  chat: string; app: string; win: number; // the browser's own id
  windowId: number; // macOS's id
  failed?: boolean; until: number;
  fresh?: boolean; // no page opened yet in the job now running
}

async function osascript(script: string): Promise<string> {
  const p = Bun.spawn(["osascript", "-e", script], { stdout: "pipe", stderr: "pipe" });
  const late = setTimeout(() => p.kill(), 5000);
  const [out, err, code] = await Promise.all([new Response(p.stdout).text(), new Response(p.stderr).text(), p.exited]);
  clearTimeout(late);
  if (code !== 0) throw new Error(err.trim().slice(0, 160) || "the browser did not answer");
  return out.trim();
}

export class OniWindows {
  private all: Own[];
  constructor(
    readonly extensions = new Extensions(),
    private readonly file = WINDOWS_FILE,
    private readonly script = osascript,
    private readonly now = Date.now,
    private readonly inFront = isInFront,
    private readonly start = async (app: AppInfo) => { await Bun.spawn(["/usr/bin/open", "-g", "-b", app.bundle_id, "--args", "--no-startup-window"], { stdout: "ignore", stderr: "ignore" }).exited; },
  ) {
    try { this.all = JSON.parse(readFileSync(file, "utf8")); } catch { this.all = []; }
    for (const w of this.all) w.until ??= this.now() + STAYS.unknown; // busy when Stage went away
  }
  /** written once the extension has been connected in a browser: only then is it worth starting that browser for it */
  private seen(app: string): string { return `${this.file}.${app.replace(/\W+/g, "-")}`; }
  hear(socket: Socket, raw: string): void {
    const app = this.extensions.hear(socket, raw);
    if (app) try { writeFileSync(this.seen(app), ""); } catch { /* only a shortcut */ }
  }
  private save(): void {
    try {
      mkdirSync(dirname(this.file), { recursive: true });
      writeFileSync(`${this.file}.tmp`, JSON.stringify(this.all, (_, v) => (v === Infinity ? undefined : v)), { mode: 0o600 });
      renameSync(`${this.file}.tmp`, this.file);
    } catch (e: any) { console.log(`[windows] not saved: ${String(e?.message ?? e).slice(0, 120)}`); }
  }
  private tell(app: string, body: string): Promise<string> { return this.script(`tell application ${JSON.stringify(app)}\n${body}\nend tell`); }

  /** the window this chat already works in */
  async mine(driver: Driver, chat: string, app: string): Promise<WindowRef | undefined> {
    const own = this.all.find((w) => w.chat === chat && w.app === app);
    if (!own) return undefined;
    const win = (await windowsOf(driver, app)).find((w) => w.windowId === own.windowId);
    if (!win) { this.all = this.all.filter((w) => w !== own); this.save(); return undefined; } // the user closed it
    if (own.until !== Infinity) own.fresh = true;
    own.until = Infinity;
    driver.own?.(win.windowId);
    return win;
  }

  /** a window can be made in this browser without it coming to the front. It is started if need be, without a window */
  async ready(app: AppInfo): Promise<boolean> {
    if (app.name === "Safari" || this.extensions.has(app.name)) return true;
    if (app.running || !existsSync(this.seen(app.name))) return false;
    await this.start(app);
    for (const t = performance.now(); performance.now() - t < 6000; await Bun.sleep(100)) if (this.extensions.has(app.name)) return true;
    return false;
  }

  /** open addresses in this chat's window, making it if there is none yet (or if there are several addresses: one tab each).
   * No address: just a new window */
  async open(driver: Driver, chat: string, app: string, addresses: string): Promise<WindowRef> {
    const urls = addresses.split(/\s+/).filter(Boolean).map((u) => {
      const c = checkUrl(u, app);
      if (!c.ok) throw new Error(`refused to open ${u.slice(0, 80)}: ${c.why}`);
      return c.url;
    });
    const have = urls.length === 1 ? await this.mine(driver, chat, app) : undefined;
    if (have) {
      const own = this.all.find((w) => w.windowId === have.windowId)!, { win, fresh } = own;
      own.fresh = false;
      this.opened.set(have.windowId, performance.now());
      if (this.extensions.has(app)) await this.extensions.ask(app, "go", { win, url: urls[0], fresh });
      else if (app === "Safari") await this.tell(app, `set URL of current tab of window id ${win} to ${JSON.stringify(urls[0])}`);
      else throw new NoExtension(app);
      return have;
    }
    if (app !== "Safari" && !this.extensions.has(app)) throw new NoExtension(app);
    const old = new Set((await windowsOf(driver, app)).map((w) => w.windowId));
    const own: Own = { chat, app, win: 0, windowId: 0, until: Infinity };
    if (app === "Safari") {
      const more = urls.slice(1).map((u) => `tell window id n to make new tab with properties {URL:${JSON.stringify(u)}}\n`).join("");
      own.win = Number(await this.tell(app, `make new document${urls[0] ? ` with properties {URL:${JSON.stringify(urls[0])}}` : ""}\nset n to id of window 1\n${more}return n`));
    } else own.win = (await this.extensions.ask(app, "open", { urls })).win;
    // behind the user's own windows of this browser
    void this.tell(app, `set index of window id ${own.win} to (count windows)`).catch(() => undefined);
    for (const t = performance.now(); performance.now() - t < 5000; await Bun.sleep(60)) {
      const win = (await windowsOf(driver, app)).find((w) => !old.has(w.windowId));
      if (!win) continue;
      own.windowId = win.windowId;
      driver.own?.(win.windowId);
      this.all.push(own);
      this.opened.set(win.windowId, performance.now());
      this.save();
      return win;
    }
    void this.shut(own).catch(() => undefined);
    throw new Error(`${app} opened no window that can be read`);
  }

  /** when each window was last sent to an address */
  private readonly opened = new Map<number, number>();

  /** waits until the page of one of these windows has loaded, at most `longest` ms, without reading it */
  async arrive(windowId: number, longest: number): Promise<void> {
    const own = this.all.find((w) => w.windowId === windowId && this.extensions.has(w.app));
    if (own) await this.extensions.ask(own.app, "arrive", { win: own.win, longest }).catch(() => undefined);
  }

  /** A page that a click led to stays without content in a window out of view (live: 19 s and more), and nothing done to that tab
   * changes it. Turning to an empty tab and back may, and keeps the page as it is (`shown` tells); if not, its address in a new
   * tab is there in 0.2 s, but what a form led to is lost by that. false: not one of these windows */
  async wake(windowId: number, shown?: () => Promise<boolean>): Promise<boolean> {
    const own = this.all.find((w) => w.windowId === windowId && this.extensions.has(w.app));
    if (!own) return false;
    if (shown) try {
      const t = performance.now(), ms = () => Math.round(performance.now() - t);
      await this.extensions.ask(own.app, "turn", { win: own.win });
      // opened only now: opening it once more would start the load from the beginning (live: a site that takes 3 s took 12)
      const recent = performance.now() - (this.opened.get(windowId) ?? -Infinity) < 20_000;
      while (ms() < (recent ? 900 : 700)) {
        if (await shown()) { console.log(`[page] shown after turning to it again (${ms()} ms)`); return true; }
        await Bun.sleep(60);
      }
      console.log(`[page] not shown by turning to it again (${ms()} ms)${recent ? "" : ": its address is opened"}`);
      if (recent) return true;
    } catch { /* an older extension: by its address */ }
    try {
      const url = await this.tell(own.app, `get URL of active tab of window id ${own.win}`);
      if (/^https?:/.test(url)) {
        this.opened.set(windowId, performance.now()); // it gets its 20 s as well: a slow server was cut off every 3 s (live)
        await this.extensions.ask(own.app, "go", { win: own.win, url });
      }
    } catch { /* the page is read as it is */ }
    return true;
  }

  /** a job of this chat ended: its windows stay until the chat is done, or the user keeps them */
  rest(chat: string, app: string, how: { ok: boolean; keep: boolean }): void {
    if (how.keep) this.all = this.all.filter((w) => w.chat !== chat || w.app !== app);
    for (const w of this.all) if (w.chat === chat && w.app === app) {
      if (this.extensions.has(app)) void this.extensions.ask(app, "rest", { win: w.win }).catch(() => undefined);
      w.failed = !how.ok; w.until = this.now() + (how.ok ? STAYS.unknown : STAYS.failed);
    }
    this.save();
  }
  /** the chat's turn is over */
  done(chat: string): void {
    for (const w of this.all) if (w.chat === chat && !w.failed && w.until !== Infinity) w.until = Math.min(w.until, this.now() + STAYS.done);
    this.save();
  }

  private async shut(w: Own): Promise<void> {
    if (this.extensions.has(w.app)) await this.extensions.ask(w.app, "close", { win: w.win });
    else await this.tell(w.app, `close window id ${w.win}`);
  }
  /** close what is no longer needed; a window the user is looking at stays as long as they do */
  async sweep(driver: Driver, apps: AppInfo[]): Promise<void> {
    for (const w of this.all.filter((x) => x.until <= this.now())) {
      const there = (await windowsOf(driver, w.app)).some((x) => x.windowId === w.windowId);
      const app = apps.find((a) => a.name === w.app);
      if (there && app && (await this.inFront(app))) {
        const looking = Number(await this.tell(w.app, "get id of window 1").catch(() => "0")) === w.win;
        if (looking) { w.until = this.now() + STAYS.done; continue; }
      }
      if (there) await this.shut(w).catch((e) => console.log(`[windows] not closed: ${String(e?.message ?? e).slice(0, 120)}`));
      this.all = this.all.filter((x) => x !== w);
    }
    this.save();
  }
  get waiting(): boolean { return this.all.some((w) => w.until <= this.now()); }
}

/** the folder to load in the browser: a copy of extension/ with this launch's port and token */
export function writeExtension(port: number, token: string, to = join(homedir(), "Library", "Application Support", "Stage", "Oni browser extension")): string {
  mkdirSync(to, { recursive: true, mode: 0o700 });
  for (const f of ["manifest.json", "worker.js"]) {
    const text = readFileSync(join(import.meta.dir, "..", "extension", f), "utf8");
    if (!existsSync(join(to, f)) || readFileSync(join(to, f), "utf8") !== text) writeFileSync(join(to, f), text);
  }
  writeFileSync(join(to, "connect.json"), JSON.stringify({ port, token }), { mode: 0o600 });
  return to;
}
