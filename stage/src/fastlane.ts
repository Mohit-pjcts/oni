// Stage's fast lane: clicks and text inserts for the Backstage agents, sent straight through the accessibility API by a
// small native helper (native/FastLane.swift), instead of through Cua Driver's single input lane. It reads browser windows
// too (a page in Safari: 0.2 s instead of 2-3 s).
// Measured: 2-4 ms per action instead of ~0.6 s, and agents in different apps really act at the same time.
// Anything the fast lane can't do safely comes back as not ok (nothing was done), and the driver uses Cua for it.
// "uncertain" means the action MAY have happened (no answer in time, or AX error -25205): the caller must re-observe
// before trying again, never redo it blindly. FAST_INPUT=off turns it off.
import type { Subprocess } from "bun";
import { existsSync, mkdirSync, statSync } from "node:fs";
import { join } from "node:path";
import type { Rect } from "./contracts.ts";

const ROOT = join(import.meta.dir, "..");
const SRC = join(ROOT, "native", "FastLane.swift");
const BIN = join(ROOT, "native", "build", "fastlane");

/** the element, and the window it must be in (the helper refuses a same-looking element in any other window of the app) */
export interface FastTarget {
  pid: number; frame: Rect; role: string; label?: string;
  /** the agent's window: its CGWindowID, plus its frame and title (the check used when the id can't be read) */
  windowId: number; winFrame?: Rect; winTitle?: string;
  /** the element itself, when the helper read the window: which read, and its position in it */
  snap?: number; ref?: number;
  /** "keys": the text comes instead of what the field holds */
  replace?: boolean;
  /** "choose": the window is Oni's own and out of view, so no key gets there */
  unseen?: boolean;
}
/** ok = done; !ok && !uncertain = nothing was done (safe to use Cua); uncertain = it may have happened */
export interface FastResult { ok: boolean; ms: number; how?: string; error?: string; uncertain?: boolean; /** "link": where it leads, and the page it is on */ url?: string; page?: string }

/** one element of a window the helper read (FastLane.swift has the meaning of each letter) */
export interface FastRow { r: string; t?: string; n?: string; v?: string; h?: string; f?: [number, number, number, number]; a: string[]; p?: number; d: number; x?: boolean }
export interface FastRead { snap: number; elements: FastRow[]; truncated: boolean; ms: number }
type FastOp = "press" | "type" | "focus" | "confirm" | "keys" | "key" | "choose" | "set" | "link" | "fill";
export const KEY_CODES = { return: 36, tab: 48, escape: 53 } as const;
/** a read stops here and hands over what it has; a page of 4,000 elements takes under a second */
export const READ_BUDGET_MS = 2500;

/** the helper never starts an action later than this after the request was sent (it checks right before acting) */
export const ACT_DEADLINE_MS = 1500;
/** then the caller stops waiting: > ACT_DEADLINE_MS + the helper's 0.5 s AX timeout, so a live helper always answers first */
export const ANSWER_TIMEOUT_MS = 2500;

/** labels that can't identify one element: empty, or internal class names shared by many ("ICMNoteListCell") */
export function unusableLabel(label: string | undefined): boolean {
  const t = (label ?? "").trim();
  return !t || /^_NS:\d+$/.test(t) || /^_SC_/.test(t) || /^[A-Z]{2,}[A-Za-z]+(Cell|View|Row|Item)[A-Za-z]*$/.test(t);
}

/** the JSON request sent to the helper (exported for tests) */
export function requestLine(id: number, op: FastOp, t: FastTarget, text?: string, now = Date.now()) {
  const w = t.winFrame;
  return {
    id, op, pid: t.pid, x: t.frame.x, y: t.frame.y, w: t.frame.w, h: t.frame.h, role: t.role, label: t.label ?? "", text,
    windowId: t.windowId, winTitle: t.winTitle, ...(w ? { wx: w.x, wy: w.y, ww: w.w, wh: w.h } : {}),
    ...(t.snap !== undefined ? { snap: t.snap, ref: t.ref } : {}), ...(t.replace ? { replace: true } : {}), ...(t.unseen ? { unseen: true } : {}),
    deadline: now + ACT_DEADLINE_MS,
  };
}

export class FastLane {
  private proc?: Subprocess<"pipe", "pipe", "ignore">;
  private next = 1;
  private waiting = new Map<number, (r: FastResult) => void>();
  private reading = new Map<number, (r: any) => void>();
  private state: "starting" | "on" | "off" = "starting";
  private ready: Promise<void>;
  reason = "";
  private restarts = 0;

  constructor() {
    this.ready = this.start().catch((e) => this.off(String(e?.message ?? e)));
  }

  /** usable right now (it never makes a caller wait for start-up) */
  get on() { return this.state === "on"; }

  async whenReady() { await this.ready; return this.on; }

  private off(why: string) {
    this.state = "off";
    this.reason = why;
    // requests already sent may have been acted on before the helper stopped
    for (const r of this.waiting.values()) r({ ok: false, ms: 0, error: "fast lane stopped", uncertain: true });
    this.waiting.clear();
    for (const r of this.reading.values()) r(undefined);
    this.reading.clear();
    console.log(`[fast lane] off: ${why} (clicks and typing go through Cua)`);
  }

  private async start() {
    if (process.env.FAST_INPUT === "off") return this.off("FAST_INPUT=off");
    if (process.platform !== "darwin") return this.off("macOS only");
    // (re)build when missing or older than its source: a few seconds, once
    const stale = !existsSync(BIN) || statSync(BIN).mtimeMs < statSync(SRC).mtimeMs;
    if (stale) {
      mkdirSync(join(ROOT, "native", "build"), { recursive: true });
      const b = Bun.spawnSync(["swiftc", "-O", "-swift-version", "5", SRC, "-o", BIN, "-framework", "AppKit", "-framework", "ApplicationServices"], { stderr: "pipe" });
      if (b.exitCode !== 0) return this.off(`could not build the helper: ${b.stderr.toString().split("\n").find((l) => /error/.test(l)) ?? "swiftc failed"}`);
    }
    const proc = Bun.spawn([BIN], { stdin: "pipe", stdout: "pipe", stderr: "ignore" });
    this.proc = proc;
    const first = new Promise<any>((resolve) => this.readLines(proc, resolve));
    const hello = await Promise.race([first, Bun.sleep(stale ? 20_000 : 5000).then(() => undefined)]);
    // macOS checks a program that was only just built before it runs for the first time: that alone took over 3 s (live)
    if (!hello?.ready) return this.off("the helper didn't start");
    if (!hello.trusted) return this.off("no Accessibility permission for the app that runs Backstage (System Settings › Privacy & Security › Accessibility)");
    this.state = "on";
    proc.exited.then(() => {
      if (this.state !== "on") return;
      this.off("the helper exited");
      if (this.restarts++ < 5) setTimeout(() => { this.state = "starting"; this.start().catch((e) => this.off(String(e?.message ?? e))); }, 1000).unref?.();
    });
    console.log("[fast lane] on: clicks and native text fields go straight through accessibility; Cua for the rest");
  }

  private async readLines(proc: Subprocess<"pipe", "pipe", "ignore">, hello: (j: any) => void) {
    const dec = new TextDecoder();
    let buf = "";
    let first = true;
    const reader = proc.stdout.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i: number;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i);
        buf = buf.slice(i + 1);
        let j: any;
        try { j = JSON.parse(line); } catch { continue; }
        if (first) { first = false; hello(j); continue; }
        const read = this.reading.get(j.id);
        if (read) { read(j); continue; }
        const done = this.waiting.get(j.id);
        if (done) { this.waiting.delete(j.id); done({ ok: !!j.ok, ms: j.ms ?? 0, how: j.how, error: j.error, uncertain: !!j.uncertain, ...(j.url !== undefined ? { url: j.url, page: j.page } : {}) }); }
      }
    }
  }

  /** everything in a window but mere boxes; undefined = read it through Cua */
  async read(pid: number, windowId: number, budget = READ_BUDGET_MS, wake = false): Promise<FastRead | undefined> {
    if (!this.on || !this.proc || !windowId) return undefined;
    const id = this.next++;
    const t0 = performance.now();
    const answer = new Promise<any>((resolve) => this.reading.set(id, resolve));
    this.proc.stdin.write(JSON.stringify({ id, op: "read", pid, windowId, budget, wake }) + "\n");
    this.proc.stdin.flush();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const j = await Promise.race([answer, new Promise<undefined>((resolve) => { timer = setTimeout(() => resolve(undefined), budget + 1500); })]);
    clearTimeout(timer);
    this.reading.delete(id);
    return j?.ok ? { snap: j.snap, elements: j.elements ?? [], truncated: !!j.truncated, ms: Math.round(performance.now() - t0) } : undefined;
  }

  private request(op: FastOp, t: FastTarget, text?: string, code?: number): Promise<FastResult> {
    if (!this.on || !this.proc) return Promise.resolve({ ok: false, ms: 0, error: "fast lane off" });
    if (t.snap === undefined && unusableLabel(t.label)) return Promise.resolve({ ok: false, ms: 0, error: "no usable label to verify the element by" });
    if (!t.windowId && !(t.winFrame && t.winTitle !== undefined)) return Promise.resolve({ ok: false, ms: 0, error: "no window to check the element against" });
    const id = this.next++;
    const msg = { ...requestLine(id, op, t, text), ...(code === undefined ? {} : { code }) };
    return new Promise<FastResult>((resolve) => {
      const timer = setTimeout(() => {
        // the helper may still be acting: say so (the caller must look before redoing it), and log what it did late
        this.waiting.set(id, (late) => {
          this.waiting.delete(id);
          console.log(`[fast lane] late answer for ${op} #${id}: ${late.ok ? "it DID happen" : late.uncertain ? "it may have happened" : "nothing done"} (${late.error ?? late.how ?? ""})`);
        });
        setTimeout(() => this.waiting.delete(id), 30000).unref?.();
        resolve({ ok: false, uncertain: true, ms: ANSWER_TIMEOUT_MS, error: `no answer in ${ANSWER_TIMEOUT_MS / 1000} s: it may still have happened` });
      }, ANSWER_TIMEOUT_MS);
      this.waiting.set(id, (r) => { clearTimeout(timer); resolve(r); });
      this.proc!.stdin.write(JSON.stringify(msg) + "\n");
      this.proc!.stdin.flush();
    });
  }

  link(t: FastTarget) { return this.request("link", t); }
  press(t: FastTarget) { return this.request("press", t); }
  type(t: FastTarget, text: string) { return this.request("type", t, text); }
  /** the app's keyboard focus, to an element the helper read: keys sent to the app then arrive there */
  focus(t: FastTarget) { return this.request("focus", t); }
  confirm(t: FastTarget) { return this.request("confirm", t); }
  /** text into a field of a web page, as key presses */
  keys(t: FastTarget, text: string) { return this.request("keys", t, text); }
  /** the same without keys, for a page out of view */
  fill(t: FastTarget, text: string) { return this.request("fill", t, text); }
  key(t: FastTarget, key: keyof typeof KEY_CODES) { return this.request("key", t, undefined, KEY_CODES[key]); }
  /** the whole text of a native field, in place of what it held */
  set(t: FastTarget, text: string) { return this.request("set", t, text); }
  /** an entry of a drop-down in a web page */
  choose(t: FastTarget, name: string) { return this.request("choose", t, name); }
}
