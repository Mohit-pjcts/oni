// CliDriver: every action is one `cua-driver call <tool> '<json>'` subprocess.
// Why a subprocess per call: ~0.02 s overhead, every call is its own daemon connection (so two agents observe in
// parallel), it survives daemon restarts, and every logged call can be pasted into a terminal and replayed.
import { TEXT_INPUT } from "./perceive.ts";
import { MESSAGE_FIELD } from "./compile.ts";
import type {
  ActionResult, AppInfo, AxElement, Channel, Driver, DriverErrorCode, AgentName, Observation, Rect, WindowRaw, WindowRef,
} from "./contracts.ts";

import { FastLane, unusableLabel, type FastRead, type FastResult, type FastTarget } from "./fastlane.ts";

const BIN = Bun.which("cua-driver") ?? `${process.env.HOME}/.local/bin/cua-driver`;

/** timedOut: the call was killed at its timeout; timeoutMs: the timeout it ran with */
export interface RawCall { json: any; raw: string; exit: number; ms: number; cli: string; timedOut?: boolean; timeoutMs?: number }

/** SIGTERM at the timeout, SIGKILL this long after it if the process is still there */
export const KILL_GRACE_MS = 1500;

/**
 * run a command with a hard time limit: SIGTERM at timeoutMs, SIGKILL after the grace period, and its output is not
 * waited for more than 2 s after it exits (a grandchild still holding the pipe must not hang the agent)
 */
export async function runLimited(cmd: string[], timeoutMs: number, graceMs = KILL_GRACE_MS): Promise<{ out: string; err: string; exit: number; timedOut: boolean }> {
  const proc = Bun.spawn(cmd, { stdout: "pipe", stderr: "pipe" });
  let timedOut = false;
  let hardKill: ReturnType<typeof setTimeout> | undefined;
  const killer = setTimeout(() => {
    timedOut = true;
    proc.kill("SIGTERM");
    hardKill = setTimeout(() => { if (proc.exitCode === null && proc.signalCode === null) proc.kill("SIGKILL"); }, graceMs);
  }, timeoutMs);
  const reads = Promise.all([new Response(proc.stdout).text(), new Response(proc.stderr).text()]);
  const exit = await proc.exited;
  clearTimeout(killer);
  clearTimeout(hardKill);
  let drained: ReturnType<typeof setTimeout> | undefined;
  const [out, err] = await Promise.race([reads, new Promise<[string, string]>((res) => { drained = setTimeout(() => res(["", ""]), 2000); })]);
  clearTimeout(drained);
  return { out, err, exit, timedOut };
}

export async function cua(tool: string, args: object, timeoutMs = 15000): Promise<RawCall> {
  const body = JSON.stringify(args);
  const cli = `cua-driver call ${tool} '${body}'`;
  const t0 = performance.now();
  const { out, err, exit, timedOut } = await runLimited([BIN, "call", tool, body], timeoutMs);
  const ms = performance.now() - t0;
  let json: any;
  try { json = JSON.parse(out); } catch { json = undefined; }
  return { json, raw: (out + err).trim(), exit, ms, cli, timedOut, timeoutMs };
}

export function classifyError(rc: RawCall): { code: DriverErrorCode; detail: string } | undefined {
  const text = rc.raw;
  if (rc.json === undefined) {
    if (/permissions_pending/.test(text)) return { code: "permissions_pending", detail: text.slice(0, 200) };
    if (/session has ended/.test(text)) return { code: "session_ended", detail: text.slice(0, 200) };
    // the call's own timeout (4-30 s depending on the tool), not one fixed number
    const timedOut = !!rc.timedOut || rc.ms >= (rc.timeoutMs ?? 15000) - 100;
    return { code: timedOut ? "timeout" : "other", detail: text.slice(0, 200) || (timedOut ? `no answer in ${Math.round((rc.timeoutMs ?? rc.ms) / 1000)} s` : "empty output") };
  }
  const j = rc.json;
  if (j.effect === "refused" || j.status === "refused") {
    const reason: string = j.escalation?.reason ?? j.refusal?.message ?? "refused";
    let code: DriverErrorCode = "refused";
    // a Save panel is its own window that accessibility cannot attribute to the app's main window: Cua refuses every
    // action on its elements ("could not be proven to belong to window N"). Checked BEFORE the stale-token case below,
    // which matches the same words and would only re-read the window and try the same refused action again
    if (j.code === "element_outside_target_window" || /could not be proven to belong|outside_target_window|ax_unresolved/i.test(reason)) code = "outside_window";
    else if (/same_pid_keyboard|other eligible top-level/.test(reason)) code = "keyboard_ambiguity";
    else if (/background text route|background_unavailable|cannot establish a safe/i.test(reason)) code = "background_unavailable";
    else if (/minimi|hidden/.test(reason)) code = "minimized_or_hidden";
    else if (/could not be proven|stale/.test(reason)) code = "stale_element_token";
    return { code, detail: reason.slice(0, 240) };
  }
  if (j.error) return { code: "other", detail: JSON.stringify(j.error).slice(0, 240) };
  return undefined;
}

function toResult(rc: RawCall): ActionResult {
  let err = classifyError(rc);
  // AXError -25205 (kAXErrorCannotComplete) is often returned although the press DID happen (seen live on Notes'
  // "New Note" and Reminders' "Add Reminder"): treat it as unverified; the next observation shows what really happened
  if (err && /-25205/.test(err.detail)) err = undefined;
  const route: string | undefined = rc.json?.route;
  const channel: Channel = route === "synthetic_events" ? "synthetic" : route === "global_input" ? "foreground" : "ax";
  return { ok: !err, effect: rc.json?.effect, route, channel, error: err, ms: Math.round(rc.ms), cli: rc.cli };
}

/**
 * a fast-lane answer as an action result. undefined = nothing was done: use Cua. An UNCERTAIN answer (no reply in time,
 * or AX -25205) is returned as not ok with effect "uncertain" and is NOT redone through Cua: the press or insert may
 * have happened, so the caller must look at the window again before trying again (or it may press twice).
 */
export function fastToAction(r: FastResult, cli: string): ActionResult | undefined {
  if (r.ok) return { ok: true, route: "fast_lane", channel: "ax", ms: Math.round(r.ms), cli };
  if (!r.uncertain) return undefined;
  const code: DriverErrorCode = /no answer/.test(r.error ?? "") ? "timeout" : "other";
  return { ok: false, effect: "uncertain", route: "fast_lane", channel: "ax", ms: Math.round(r.ms), cli, error: { code, detail: `uncertain: ${r.error ?? "?"}; look at the window before trying again` } };
}

/** browsers, whose windows the fast lane reads. Safari gives out its pages to anyone; the others only once Cua has asked */
const BROWSER = /safari|chrome|brave|arc|edge|firefox|vivaldi|opera/i;
const SAFARI = /safari/i;

/** the window with the title of the page it shows now: the one it was opened with is the page before a click */
export function titled(w: WindowRef, elements: AxElement[]): WindowRef {
  const title = clean(elements.find((e) => e.role === "AXWindow")?.label ?? "").replace(/ [-\u2013\u2014] (Brave|Google Chrome|Chromium|Microsoft\W+Edge|Arc|Vivaldi|Opera|Mozilla Firefox|Firefox)( [-\u2013\u2014] .*)?$/, "");
  return title && title !== w.title ? { ...w, title } : w;
}

/** a window the fast lane read, in the form Cua gives: the elements that can be used, and all the text as its tree */
export function fromFastRead(r: FastRead): { elements: AxElement[]; markdown: string } {
  const elements: AxElement[] = [], lines: string[] = [];
  const page = new Set<number>(); // in a web page (parents come before their children)
  r.elements.forEach((e, i) => {
    if (e.r === "AXWebArea" || (e.p !== undefined && page.has(e.p))) page.add(i);
    const number = e.r === "AXIncrementor" && page.has(i); // a field for a number: text goes into it like into any other
    // a search box of several lines (Google, DuckDuckGo) is a search box, not a text that someone wrote
    const search = e.r === "AXTextArea" && page.has(i) && (e.t ?? "").length <= 60 && /\bsearch\b/i.test(e.t ?? "") && !MESSAGE_FIELD.test(e.t ?? "");
    const role = number ? "AXTextField" : search ? "AXSearchField" : e.r;
    const value = e.v ?? e.h; // an empty field shows its prompt
    const own = e.t ?? e.n; // a field without a name is called by its prompt, also when something is in it (live: Instagram's message box)
    const flat = (s: string) => s.replace(/\s*\n\s*/g, " ");
    lines.push(`${"  ".repeat(e.d)}- ${e.x ? "" : `[${i}] `}${e.r}${e.t ? ` "${flat(e.t)}"` : ""}${value ? ` = "${flat(value)}"` : ""}${e.n ? ` (${flat(e.n)})` : ""}`);
    if (e.x) return;
    elements.push({
      index: i, parent: e.p, depth: e.d, token: `fast:${r.snap}:${i}`, role, ...(role === e.r ? {} : { native: e.r }), label: own || (TEXT_INPUT.has(role) && e.h ? e.h : own ?? (number ? undefined : e.v)), value,
      frame: e.f ? { x: e.f[0], y: e.f[1], w: e.f[2], h: e.f[3] } : undefined, actions: e.a,
    });
  });
  return { elements, markdown: lines.join("\n") };
}

/** what an element was when it was read, and in which window */
interface Seen { pid: number; role: string; native?: string; label?: string; frame?: Rect; windowId: number; winFrame?: Rect; winTitle?: string; actions?: string[]; snap?: number; ref?: number; nth?: number; page?: boolean }

/**
 * the same element on a read by Cua: the same role and name, nearest to where it was; when it has no place, the same one
 * in reading order. undefined = it is not there, or it cannot be told apart
 */
export function matchSeen(els: AxElement[], was: Pick<Seen, "role" | "label" | "frame" | "nth">): AxElement | undefined {
  const same = els.filter((e) => e.token && e.role === was.role && clean(e.label ?? "") === clean(was.label ?? ""));
  if (!was.frame) return same.length === 1 ? same[0] : was.nth === undefined ? undefined : same[was.nth];
  const off = (e: AxElement) => e.frame ? Math.max(Math.abs(e.frame.x - was.frame!.x), Math.abs(e.frame.y - was.frame!.y)) : Infinity;
  const best = same.sort((a, b) => off(a) - off(b))[0];
  return best && off(best) <= 4 ? best : undefined;
}

/** what the fast lane puts into a control: text (as such, or key by key), one key, or the entry of a drop-down */
type FastInput = "type" | "keys" | "key" | "choose" | "set" | "fill";

/** an action done on screen, for the overlay (a flash in the agent's colour where it pressed or typed) */
export interface ActionNote { agent: AgentName; frame: Rect; kind: "press" | "type"; via: "fast" | "cua"; windowId?: number }

/** an app's window that takes longer than this to read is read by Cua, which can stop at a depth */
const APP_BUDGET_MS = 2000;

/** longer text is pasted: a page gets 2 ms per key */
const MAX_KEYS = 200;

/** answers of Cua's that mean it sent nothing */
const REFUSED = new Set<string>(["refused", "outside_window", "keyboard_ambiguity", "background_unavailable", "minimized_or_hidden", "stale_element_token"]);

/** app and window names can carry invisible direction marks ("\u200eWhatsApp"): the name the user types has none */
const clean = (s: string) => String(s ?? "").replace(/[\u200e\u200f\u202a-\u202e\u2066-\u2069]/g, "").trim();

export class CliDriver implements Driver {
  readonly clickMs: number[] = [];
  /** clicks and native text inserts straight through accessibility; Cua for everything else and as the fallback */
  readonly fast = new FastLane();
  /** uncertain: fast-lane actions that may or may not have happened (not redone through Cua) */
  readonly counts = { fast: 0, cua: 0, fellBack: 0, uncertain: 0 };
  /** what each element token pointed at when it was read, and in which window: lets the fast lane find the same element */
  private seen = new Map<string, Seen>();
  /** when Cua last read a window of a browser that gives out its pages only once Cua has asked: by pid */
  private woken = new Map<number, number>();
  onAction?: (n: ActionNote) => void;
  /** Cua's own gliding cursors (also played for fast-lane actions, see glide); off only when the overlay draws the agents' cursors instead (one cursor per agent, not two) */
  cuaCursors = true;

  /** a session that ended (5 min idle, or end_session) refuses calls until start_session: revive it, retry once */
  private async call(agent: AgentName, tool: string, args: object, timeoutMs?: number): Promise<RawCall> {
    let rc = await cua(tool, args, timeoutMs);
    if (classifyError(rc)?.code === "session_ended") {
      await this.ensureSession(agent);
      rc = await cua(tool, args, timeoutMs);
    }
    return rc;
  }

  async ensureSession(agent: AgentName): Promise<void> {
    await cua("start_session", { session: agent });
    // the cursor glide, not the input lock, dominated click time: 150 ms glide + no dwell = ~0.6 s per click (measured)
    await cua("set_agent_cursor_motion", { session: agent, glide_duration_ms: 150, dwell_after_click_ms: 0 });
    if (!this.cuaCursors) await cua("set_agent_cursor_enabled", { session: agent, enabled: false });
  }

  async listWindows(): Promise<{ windows: WindowRaw[] }> {
    // normally ~60 ms; the CLI occasionally hangs, so a short timeout and one retry instead of waiting 15 s
    let rc = await cua("list_windows", {}, 4000);
    if (!rc.json) rc = await cua("list_windows", {}, 8000);
    if (!rc.json) throw new Error(`list_windows failed: ${rc.raw.slice(0, 200)}`);
    for (const w of rc.json.windows ?? []) { w.app_name = clean(w.app_name); w.title = clean(w.title ?? ""); }
    return rc.json;
  }

  /**
   * The installed apps. Cua takes ~2 s to list them (measured) and every job asks at least once, though the list hardly ever
   * changes: the last list is used at once, and read again in the background when it is over a minute old. fresh: wait for a
   * new one (an app that is not on the list may just have been installed).
   */
  private apps?: { list: AppInfo[]; at: number };
  private appsRead?: Promise<AppInfo[]>;
  async listApps(fresh = false): Promise<AppInfo[]> {
    const read = () => (this.appsRead ??= this.readApps().finally(() => { this.appsRead = undefined; }));
    if (!this.apps || fresh) return read();
    if (Date.now() - this.apps.at > 60_000) void read().catch(() => undefined);
    return this.apps.list;
  }

  private async readApps(): Promise<AppInfo[]> {
    const rc = await cua("list_apps", {});
    const arr = Array.isArray(rc.json) ? rc.json : rc.json?.apps;
    if (!Array.isArray(arr)) throw new Error(`list_apps failed: ${rc.raw.slice(0, 200)}`);
    const list = arr.map((a: any) => ({ name: clean(a.name), bundle_id: a.bundle_id, running: !!a.running, pid: a.pid }));
    this.apps = { list, at: Date.now() };
    return list;
  }

  async launchApp(agent: AgentName, bundleId: string, urls: string[] = [], opts: { newInstance?: boolean; args?: string[] } = {}): Promise<{ pid: number }> {
    const args: any = { bundle_id: bundleId, session: agent };
    if (urls.length) args.urls = urls;
    if (opts.newInstance) args.creates_new_application_instance = true;
    if (opts.args?.length) args.additional_arguments = opts.args;
    const rc = await cua("launch_app", args, 30000);
    if (!rc.json?.pid) throw new Error(`launch_app failed: ${rc.raw.slice(0, 200)}`);
    return { pid: rc.json.pid };
  }

  async openQuick(bundleId: string, urls: string[]): Promise<void> {
    const r = await runLimited(["/usr/bin/open", "-g", "-b", bundleId, ...urls], 8000);
    if (r.exit !== 0) throw new Error(`open failed: ${r.err.slice(0, 160)}`);
  }

  private readonly ownWindows = new Set<number>();
  own(windowId: number): void { this.ownWindows.add(windowId); }

  async wakePage(app: string, title: string): Promise<boolean> {
    return (await import("./apps.ts")).wakePage(app, title);
  }

  async closeMenu(agent: AgentName, w: WindowRef, app: string): Promise<boolean> {
    const { appAnswers } = await import("./apps.ts");
    for (let i = 0; i < 3; i++) {
      if (await appAnswers(app)) return true; // no menu in the way: Escape is never sent to the page itself
      await this.pressKey(agent, w, "escape");
      await Bun.sleep(150);
    }
    return appAnswers(app);
  }

  async observe(agent: AgentName, w: WindowRef, opts?: { timeoutMs?: number; maxDepth?: number; exact?: boolean }): Promise<Observation> {
    if (!opts?.maxDepth && !opts?.exact) {
      const o = await (BROWSER.test(w.app) ? this.observeFast(agent, w) : this.observeApp(agent, w));
      if (o && !("noPage" in o)) return o;
      if (o && this.ownWindows.has(w.windowId)) return o.noPage; // Cua needs up to 8 s to find out that it cannot (live)
      const old = await this.observeCua(agent, w, opts);
      // Cua cannot find a window made behind a full-screen app; the helper can, and a browser window whose page sleeps is still a window
      return o && !old.elements.length ? o.noPage : old;
    }
    return this.observeCua(agent, w, opts);
  }

  /** a browser window, read by the fast lane; undefined = read it through Cua */
  private async observeFast(agent: AgentName, w: WindowRef): Promise<Observation | { noPage: Observation } | undefined> {
    const safari = SAFARI.test(w.app);
    if (!this.fast.on) return undefined;
    const wake = !safari && !this.woken.has(w.pid);
    const r = await this.fast.read(w.pid, w.windowId, undefined, wake);
    if (!r?.elements.length) return undefined;
    if (wake) this.woken.set(w.pid, Date.now());
    const { elements, markdown } = fromFastRead(r);
    // no page in the window: the browser has stopped giving it out (Cua asks for it again), or it is only just loading
    const page = elements.find((e) => e.role === "AXWebArea");
    const asleep = !safari && !(page && elements.some((e) => e.parent === page.index)) && Date.now() - this.woken.get(w.pid)! > 3000;
    this.remember(w, elements, r.snap);
    const seen: Observation = { agent, window: titled(w, elements), elements, truncated: r.truncated, ms: r.ms, markdown };
    return asleep ? { noPage: seen } : seen;
  }

  /**
   * the window of another app, read by the fast lane: the same list as Cua's without the menu bar, which nobody uses, in a
   * tenth of the time. undefined = Cua reads it: a window that takes too long (it can look less deep), one with next to
   * nothing in it (Cua knows how to wake it), and one that is a web page inside an app, until Cua has woken that.
   */
  private async observeApp(agent: AgentName, w: WindowRef): Promise<Observation | undefined> {
    const slow = this.tooSlow.get(w.windowId);
    if (!this.fast.on || (slow && Date.now() < slow.until)) return undefined;
    const r = await this.fast.read(w.pid, w.windowId, APP_BUDGET_MS);
    if (!r?.elements.length) return undefined;
    if (r.truncated) { // once may be a page that was just changing; again, and it is a window with long lists (Notes)
      this.tooSlow.set(w.windowId, { until: Date.now() + (slow ? 60_000 : 2000) });
      return undefined;
    }
    this.tooSlow.delete(w.windowId);
    const { elements, markdown } = fromFastRead(r);
    const page = elements.find((e) => e.role === "AXWebArea");
    const bare = elements.length < 6 && !elements.some((e) => /^AXText(Field|Area)$/.test(e.role)); // the window and its three buttons
    if (bare || (page && !(this.woken.has(w.pid) && elements.some((e) => e.parent === page.index)))) return undefined;
    this.remember(w, elements, r.snap);
    return { agent, window: w, elements, truncated: false, ms: r.ms, markdown };
  }
  private readonly tooSlow = new Map<number, { until: number }>();

  /** what each token meant, and in which window: the fast lane only acts on an element of THIS window */
  private remember(w: WindowRef, elements: AxElement[], snap?: number): void {
    const winEl = elements.find((e) => e.role === "AXWindow" && e.frame);
    const win = { pid: w.pid, windowId: w.windowId, winFrame: winEl?.frame, winTitle: winEl ? clean(winEl.label ?? "") : undefined };
    const count = new Map<string, number>();
    const page = new Set<number>(); // what is in the web page (parents come before their children)
    for (const e of elements) {
      if (e.role === "AXWebArea" || (e.parent !== undefined && page.has(e.parent))) page.add(e.index);
      if (!e.token) continue;
      const key = `${e.role}:${clean(e.label ?? "")}`, nth = count.get(key) ?? 0;
      count.set(key, nth + 1);
      this.seen.set(e.token, { role: e.role, native: e.native, label: e.label, frame: e.frame, actions: e.actions, nth, page: page.has(e.index), ...win, ...(snap === undefined ? {} : { snap, ref: e.index }) });
    }
    if (this.seen.size > 20000) this.seen = new Map([...this.seen].slice(-8000));
  }

  /**
   * Cua's token for an element: its own as it is; one the fast lane read is looked up in a read by Cua. That read is slow
   * on a page, so only what the fast lane can't do itself comes here. undefined = the element is no longer there.
   */
  private async cuaToken(agent: AgentName, w: WindowRef, token: string): Promise<string | undefined> {
    const was = this.seen.get(token);
    if (!token.startsWith("fast:")) return token;
    return was && matchSeen((await this.observeCua(agent, w)).elements, { ...was, role: was.native ?? was.role })?.token;
  }

  private gone(what: string): ActionResult {
    return { ok: false, channel: "ax", ms: 0, cli: what, error: { code: "stale_element_token", detail: "the element is no longer in the window" } };
  }

  /** give the keyboard focus to an element the fast lane read: keys sent to the window without a token then go there */
  private async focused(w: WindowRef, token: string | undefined): Promise<boolean> {
    const el = token?.startsWith("fast:") ? this.seen.get(token) : undefined;
    return !!el && el.windowId === w.windowId && (await this.fast.focus(this.target(el))).ok;
  }

  private target(el: Seen): FastTarget {
    return {
      pid: el.pid, frame: el.frame ?? { x: 0, y: 0, w: 0, h: 0 }, role: el.native ?? el.role, label: el.label, windowId: el.windowId, winFrame: el.winFrame, winTitle: el.winTitle,
      ...(el.snap === undefined ? {} : { snap: el.snap, ref: el.ref }),
    };
  }

  /**
   * a keyboard call of Cua's on an element: on one the fast lane read, focus it and send the keys without a token. Refused
   * (nothing was sent), or the focus did not take: with Cua's own token.
   */
  private async keys(agent: AgentName, w: WindowRef, tool: string, args: any, token?: string, timeoutMs?: number): Promise<ActionResult> {
    if (await this.focused(w, token)) {
      const r = toResult(await this.call(agent, tool, args, timeoutMs));
      if (r.ok || !REFUSED.has(r.error?.code ?? "")) return r;
    }
    const own = token && (await this.cuaToken(agent, w, token));
    if (token && !own) return this.gone(tool);
    return toResult(await this.call(agent, tool, own ? { ...args, element_token: own } : args, timeoutMs));
  }

  private async observeCua(agent: AgentName, w: WindowRef, opts?: { timeoutMs?: number; maxDepth?: number }): Promise<Observation> {
    const args: any = { pid: w.pid, window_id: w.windowId, session: agent, include_screenshot: false, timeout_ms: opts?.timeoutMs ?? 3000 };
    if (opts?.maxDepth) args.max_depth = opts.maxDepth;
    const rc = await this.call(agent, "get_window_state", args, (opts?.timeoutMs ?? 3000) + 15000);
    const j = rc.json;
    if (!j) return { agent, window: w, elements: [], truncated: false, degraded: classifyError(rc)?.code ?? "other", ms: Math.round(rc.ms) };
    const elements: AxElement[] = (j.elements ?? []).map((e: any) => ({
      index: e.element_index, parent: e.parent_index ?? undefined, depth: e.depth ?? 0, token: e.element_token,
      role: e.role, label: e.label ?? undefined, value: e.value == null ? undefined : String(e.value),
      frame: e.frame ? { x: e.frame.x, y: e.frame.y, w: e.frame.w, h: e.frame.h } : undefined, actions: e.actions ?? [],
    }));
    this.remember(w, elements);
    if (elements.length) this.woken.set(w.pid, Date.now());
    return {
      agent, window: BROWSER.test(w.app) ? titled(w, elements) : w, elements, truncated: !!j.truncated,
      degraded: j.degraded_reason ? String(j.degraded_reason).split(":")[0] : undefined, ms: Math.round(rc.ms),
      markdown: typeof j.tree_markdown === "string" ? j.tree_markdown : undefined,
    };
  }

  /**
   * Cua's own agent cursor (the look the first, all-Cua prototypes had) glides to the control before a fast-lane
   * action, so it looks like a Cua one: the fast lane has no cursor of its own. `move_cursor` in its default
   * window scope moves only the visual overlay, never the real pointer (checked: the hardware pointer did not move).
   * The action does not wait for it (0.2 s each time, for looks only): one glide at a time, always to the newest place.
   * A failure here only costs the visual, never the action. STAGE_CURSORS=overlay turns this off (server.ts).
   */
  private glide(agent: AgentName, f: Rect): void {
    const busy = this.gliding.has(agent);
    this.gliding.set(agent, f);
    if (busy) return;
    void (async () => {
      for (let to: Rect | undefined = f, last: Rect | undefined; to !== last; to = this.gliding.get(agent)) {
        last = to;
        await this.call(agent, "move_cursor", { session: agent, x: to!.x + to!.w / 2, y: to!.y + to!.h / 2 }, 3000).catch(() => undefined);
      }
      this.gliding.delete(agent);
    })();
  }
  private gliding = new Map<AgentName, Rect>();

  /**
   * try the fast lane; undefined = do it through Cua (the fast lane is off, or did nothing because it couldn't do it
   * safely). An uncertain result comes back as is (not ok, effect "uncertain"): it must not be repeated through Cua.
   */
  private async tryFast(agent: AgentName, w: WindowRef, token: string, kind: "press" | FastInput, text?: string, replace = false): Promise<ActionResult | undefined> {
    const el = this.seen.get(token);
    // an element read from another window than the one this action is for: let Cua resolve the token
    if (!this.fast.on || !el || el.windowId !== w.windowId || (el.snap === undefined && (!el.frame || unusableLabel(el.label)))) return undefined;
    const t: FastTarget = { ...this.target(el), ...(kind === "choose" && this.ownWindows.has(w.windowId) ? { unseen: true } : {}) };
    if (this.cuaCursors && el.frame) this.glide(agent, el.frame);
    const go = (at: FastTarget, to = replace ? { ...at, replace } : at) => kind === "press" ? this.fast.press(to) : kind === "key" ? this.fast.key(to, text as "return") : this.fast[kind](to, text ?? "");
    let r = await go(t);
    // a page that is still being put together swaps its elements for new ones: the same control on a fresh read, once
    if (!r.ok && !r.uncertain && el.snap !== undefined && /no longer what was read|element not found/.test(r.error ?? "")) {
      const now = matchSeen((await this.observe(agent, w)).elements, el);
      const again = now?.token ? this.seen.get(now.token) : undefined;
      if (again) r = await go({ ...this.target(again), ...(t.unseen ? { unseen: true } : {}) });
    }
    const cli = `fastlane ${kind} ${el.role} "${el.label ?? ""}"${kind !== "press" ? ` "${(text ?? "").slice(0, 40)}"` : ""}`;
    if (t.unseen) console.log(`[fast lane] ${cli}: ${r.ok ? r.how : r.error} (${r.ms} ms)`);
    const result = fastToAction(r, cli);
    if (!result) {
      this.counts.fellBack++;
      console.log(`[fast lane] ${cli} → Cua (${r.error})`);
      return undefined;
    }
    if (!result.ok) {
      this.counts.uncertain++;
      console.log(`[fast lane] ${cli} → uncertain, not repeated through Cua (${r.error})`);
      return result;
    }
    this.counts.fast++;
    if (el.frame) this.onAction?.({ agent, frame: el.frame, kind: kind === "type" || kind === "keys" ? "type" : "press", via: "fast", windowId: w.windowId });
    return result;
  }

  private noteCua(agent: AgentName, token: string, kind: "press" | "type") {
    this.counts.cua++;
    const f = this.seen.get(token)?.frame;
    if (f) this.onAction?.({ agent, frame: f, kind, via: "cua" });
  }

  async linkOf(w: WindowRef, token: string): Promise<{ url?: string; page?: string } | undefined> {
    const el = this.seen.get(token);
    if (!this.fast.on || !el || el.windowId !== w.windowId || el.snap === undefined) return undefined;
    const r = await this.fast.link(this.target(el));
    return r.ok ? { url: r.url, page: r.page } : undefined;
  }

  async click(agent: AgentName, w: WindowRef, token: string, foreground = false): Promise<ActionResult> {
    // a file row of an open/save panel is a text field with AXOpen and no AXPress (a press does nothing): open it.
    // Neither the fast lane (it presses) nor a plain press applies to it
    const acts = this.seen.get(token)?.actions;
    const row = !!acts?.includes("AXOpen") && !acts.includes("AXPress");
    // an entry of an open dropdown is PICKED: Outlook's Attach File menu ignores AXPress and a pixel click (the menu closes,
    // nothing happens), and bringing the app forward closes the menu; AXPick works in the background (live, 24 Oct 2026)
    const entry = this.seen.get(token)?.role === "AXMenuItem" && !!acts?.includes("AXPick");
    const fast = foreground || row || entry ? undefined : await this.tryFast(agent, w, token, "press");
    const own = fast ? token : await this.cuaToken(agent, w, token);
    if (!own) return this.gone("click");
    const args: any = { pid: w.pid, window_id: w.windowId, element_token: own, session: agent };
    if (row) args.action = "open";
    else if (entry) args.action = "pick";
    if (foreground) args.delivery_mode = "foreground";
    const result = fast ?? toResult(await this.call(agent, "click", args));
    if (foreground) result.channel = "foreground";
    if (!fast) this.noteCua(agent, token, "press");
    this.clickMs.push(result.ms);
    if (this.clickMs.length > 20) this.clickMs.shift();
    return result;
  }

  /** a key chord. Foreground fronts the window for a moment (native menu key-equivalents ignore a background chord) */
  async hotkey(agent: AgentName, w: WindowRef, keys: string[], token?: string, foreground = false): Promise<ActionResult> {
    const args: any = { pid: w.pid, window_id: w.windowId, keys, session: agent };
    if (foreground) args.delivery_mode = "foreground";
    const r = await this.keys(agent, w, "hotkey", args, token);
    if (foreground) r.channel = "foreground";
    return r;
  }

  /**
   * a physical click at a screen position in points (desktop scope, no window): Cua's last rung for what the accessibility
   * tree cannot address. Cua reads x,y in the pixel space of the capture it is given, so take a fresh capture first and scale
   * by ITS size (live, 2026-10-22: without one the click was scaled to an old 1000-px screenshot and landed off the screen).
   */
  async clickAtFrame(agent: AgentName, f: Rect, count = 1): Promise<ActionResult> {
    const cap = await cua("get_desktop_state", { max_image_dimension: 8000, session: agent }, 8000);
    const ratio = Number(cap.json?.screenshot_width) / Number(cap.json?.screen_width);
    const id = cap.json?.capture_id;
    if (!(ratio > 0) || !id) return { ok: false, channel: "pixel", ms: Math.round(cap.ms), cli: "click desktop", error: { code: "other", detail: `no desktop capture: ${cap.raw.slice(0, 100)}` } };
    const x = Math.round((f.x + f.w / 2) * ratio), y = Math.round((f.y + f.h / 2) * ratio);
    const args: any = { x, y, scope: "desktop", capture_id: id, session: agent };
    if (count > 1) args.count = count;
    const r = toResult(await this.call(agent, "click", args));
    r.channel = "pixel";
    return r;
  }

  async typeText(agent: AgentName, w: WindowRef, token: string, text: string, foreground = false, replace = false): Promise<ActionResult> {
    if (!foreground) {
      const web = this.seen.get(token)?.page && !text.includes("\n") && text.length <= MAX_KEYS;
      const fast = await this.tryFast(agent, w, token, web ? "keys" : "type", text, web && replace);
      if (fast) return fast;
      // never a message box or another large editor: the site keeps its own record of what is in it, and would send something else
      const put = web && this.seen.get(token)!.role !== "AXTextArea" && this.ownWindows.has(w.windowId) ? await this.tryFast(agent, w, token, "fill", text, replace) : undefined;
      if (put) return put;
    }
    this.noteCua(agent, token, "type");
    // long or multi-line text is PASTED: typed as key presses it took 55 s for an itinerary, and in apps where Enter
    // sends (chats) each line break sent a fragment of it
    if (!foreground && (text.includes("\n") || text.length > 60)) {
      const r = await this.paste(agent, w, token, text);
      if (r.ok) return r;
    }
    const args: any = { pid: w.pid, window_id: w.windowId, text, session: agent };
    if (foreground) args.delivery_mode = "foreground";
    const r = await this.keys(agent, w, "type_text", args, token, 30000);
    if (foreground) r.channel = "foreground";
    return r;
  }

  /** put the text on the clipboard (checked), Cmd+V into the field, then put the user's clipboard back */
  async windowPicture(_agent: AgentName, w: WindowRef): Promise<string | undefined> {
    const { mkdirSync, existsSync } = await import("node:fs");
    const { join } = await import("node:path");
    const { tmpdir } = await import("node:os");
    const dir = join(tmpdir(), "stage-pictures");
    mkdirSync(dir, { recursive: true });
    const png = join(dir, `win-${w.windowId}-${Date.now()}.png`);
    // the window only (never the screen), no accessibility walk: just the picture
    const rc = await cua("get_window_state", { pid: w.pid, window_id: w.windowId, include_accessibility_tree: false, screenshot_out_file: png, max_image_dimension: 1280 }, 15000);
    return rc.json && existsSync(png) ? png : undefined;
  }

  async paste(agent: AgentName, w: WindowRef, token: string | undefined, text: string, foreground = false): Promise<ActionResult> {
    const t0 = performance.now();
    const before = await cua("clipboard_read", { include_text: true, session: agent });
    const saved: string | null = typeof before.json?.text === "string" ? before.json.text : null;
    const fail = (why: string): ActionResult => ({ ok: false, channel: "synthetic", ms: Math.round(performance.now() - t0), cli: "paste", error: { code: "other", detail: why } });
    const wr = await cua("clipboard_write", { text, session: agent });
    if (!wr.json || wr.json.error) return fail(`clipboard_write: ${wr.raw.slice(0, 120)}`);
    // the user's clipboard, back, on every path from here (only text can be put back: Cua reads the clipboard as text)
    const restore = async () => { if (saved !== null) await cua("clipboard_write", { text: saved, session: agent }); };
    const check = await cua("clipboard_read", { include_text: true, session: agent });
    if (check.json?.text !== text) { await restore(); return fail("the clipboard does not hold the text"); }
    // foreground: the Save panel's window takes the chord only when the app is in front (no token: the field has the focus already)
    const args: any = { pid: w.pid, window_id: w.windowId, keys: ["cmd", "v"], session: agent };
    if (foreground) args.delivery_mode = "foreground";
    const r = await this.keys(agent, w, "hotkey", args, token).finally(restore);
    return { ...r, route: "paste", ms: Math.round(performance.now() - t0), cli: `paste ${text.length} chars (clipboard, Cmd+V)` };
  }

  async pressKey(agent: AgentName, w: WindowRef, key: "escape" | "tab" | "return", token?: string, foreground = false): Promise<ActionResult> {
    const args: any = { pid: w.pid, window_id: w.windowId, key, session: agent };
    if (token && !foreground && this.seen.get(token)?.page && token.startsWith("fast:")) {
      const fast = await this.tryFast(agent, w, token, "key", key);
      if (fast) return fast;
      if (key === "return" && this.ownWindows.has(w.windowId) && this.seen.get(token)?.actions?.includes("AXConfirm")) return this.confirm(agent, w, token);
    }
    const f = token ? this.seen.get(token)?.frame : undefined;
    if (f) this.onAction?.({ agent, frame: f, kind: "press", via: "cua" });
    if (foreground) args.delivery_mode = "foreground";
    const r = await this.keys(agent, w, "press_key", args, token);
    if (foreground) r.channel = "foreground";
    return r;
  }

  async scroll(agent: AgentName, w: WindowRef, direction: "up" | "down", token?: string): Promise<ActionResult> {
    const args: any = { pid: w.pid, window_id: w.windowId, direction, by: "page", amount: 1, session: agent };
    const own = token && (await this.cuaToken(agent, w, token));
    if (own) args.element_token = own;
    return toResult(await this.call(agent, "scroll", args));
  }

  async confirm(agent: AgentName, w: WindowRef, token: string): Promise<ActionResult> {
    const el = this.seen.get(token);
    if (el?.snap !== undefined && el.windowId === w.windowId) {
      const fast = fastToAction(await this.fast.confirm(this.target(el)), `fastlane confirm ${el.role}`);
      if (fast) return fast;
    }
    const own = await this.cuaToken(agent, w, token);
    if (!own) return this.gone("confirm");
    return toResult(await this.call(agent, "click", { pid: w.pid, window_id: w.windowId, element_token: own, action: "confirm", session: agent }));
  }

  async setValue(agent: AgentName, w: WindowRef, token: string, value: string): Promise<ActionResult> {
    const el = this.seen.get(token);
    if (el?.role === "AXPopUpButton" && el.page && el.snap !== undefined) {
      const fast = await this.tryFast(agent, w, token, "choose", value);
      if (fast) return fast;
    }
    if (el?.snap !== undefined && !el.page && /^AX(TextField|TextArea|SearchField|ComboBox)$/.test(el.role)) {
      const fast = await this.tryFast(agent, w, token, "set", value);
      if (fast) return fast;
    }
    const own = await this.cuaToken(agent, w, token);
    if (!own) return this.gone("set_value");
    return toResult(await this.call(agent, "set_value", { pid: w.pid, window_id: w.windowId, element_token: own, value, session: agent }));
  }

  async endSession(agent: AgentName): Promise<void> {
    await cua("end_session", { session: agent });
  }

  medianClickMs(): number | undefined {
    if (this.clickMs.length < 3) return undefined;
    const s = [...this.clickMs].sort((a, b) => a - b);
    return s[Math.floor(s.length / 2)];
  }
}
