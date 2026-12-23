// What worked before, so that a job done often is not planned again each time. When the pilot (pilot.ts) reached a goal, the
// steps of every screen are kept under the goal with its quoted words and numbers taken out: "open the book {0} and tell me its
// price". The same kind of goal later gets those steps without asking the model, screen by screen, and a goal that is only
// similar gets them as a hint in the question.
//
// A remembered step is used only when it cannot mean something else today:
//  - the control is on the screen NOW, with the same name and role, and no more or fewer of them than last time;
//  - what is clicked is named in the goal, or the same goal has led to the same click twice. "Open the first post" is never
//    replayed: the name it had that day says nothing about today;
//  - nothing that sends, buys, deletes or submits: that is decided by the model on the screen as it is.
// The first step that does not fit ends the replay, and the model carries on from there. It also still has the last word on
// whether the goal is reached, with the same proof as always. So a stale plan costs a look, not a wrong result.
//
// Only this Mac has the file. Quoted words and numbers of a goal are not in it, passwords and messages never are.
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import type { AxElement } from "./contracts.ts";
import { hostOf, type PilotStep } from "./pilot.ts";

export const ROUTES_FILE = process.env.STAGE_ROUTES_FILE ?? join(dirname(process.env.STAGE_SERVER_FILE ?? join(homedir(), "Library/Application Support/Stage/server.json")), "routes.json");
const MOST = 400; // the longest unused go first
const ALIKE = 0.5; // share of words two goals have in common for one to be a hint for the other

export interface RouteStep { do: PilotStep["do"]; role?: string; name?: string; nth?: number; of?: number; text?: string }
export interface Look { host: string; steps: RouteStep[] }
export interface Route { app: string; goal: string; looks: Look[]; runs: number; misses: number; at: number }
interface Seen { refs: Map<number, AxElement>; names: Map<number, string> }

const REPLAYS = new Set<PilotStep["do"]>(["click", "type", "choose", "tick", "untick", "press_enter", "open_url", "compute"]);
const FINAL = /\b(send|post|submit|delete|remove|erase|discard|buy|pay|order|checkout|book now|confirm|publish|share|call|sign (?:in|out|up)|log ?(?:in|out)|unsubscribe|transfer)\b/i;
const SECRET = /\b(password|passcode|pin|otp|cvv|card number|security code)\b/i;
/** goals whose right control depends on what the page shows that day */
const CHANGES = /\b(first|second|third|last|latest|newest|oldest|recent|next|previous|top|bottom|cheapest|highest|lowest|biggest|smallest|most|least|best|worst|today|tonight|tomorrow|yesterday|now|current|new|unread|random|any|some|\d+(?:st|nd|rd|th))\b/i;
const bare = (s: string | undefined) => (s ?? "").toLowerCase().replace(/[^\p{L}\p{N}{}]+/gu, " ").trim();
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** the goal without its values, and the values in order */
export function template(goal: string): { goal: string; values: string[] } {
  const values: string[] = [];
  const put = (v: string) => { const at = values.indexOf(v); return `{${at >= 0 ? at : values.push(v) - 1}}`; };
  const t = goal.replace(/\s+/g, " ").trim()
    .replace(/"([^"]{1,200})"|“([^”]{1,200})”|(?<![\p{L}\p{N}])['‘]([^'’]{1,200})['’](?![\p{L}\p{N}])/gu, (_, a, b, c) => put(a ?? b ?? c))
    .replace(/(?<![\p{L}\p{N}{.])\d+(?:\.\d+)?(?![\p{L}\p{N}}])/gu, (n) => put(n));
  return { goal: t.toLowerCase().replace(/[.!\s]+$/, ""), values };
}
/** a control's name or a text with the goal's values taken out of it, and put back in */
const mask = (s: string, values: string[]) => values.reduce((t, v, i) => [v, encodeURIComponent(v), v.replace(/ /g, "+")].reduce((u, form) =>
  u.replace(new RegExp(`(?<![\\p{L}\\p{N}{])${escape(form)}(?![\\p{L}\\p{N}}])`, "giu"), `{${i}}`), t), s);
const fill = (s: string, values: string[], url: boolean) => s.replace(/\{(\d+)\}/g, (all, i) => (values[+i] === undefined ? all : url ? encodeURIComponent(values[+i]!) : values[+i]!));

const wordsOf = (goal: string) => new Set(bare(goal).split(" ").filter((w) => w.length > 2 && !w.startsWith("{")));
function alike(a: string, b: string): number {
  const x = wordsOf(a), y = wordsOf(b);
  const both = [...x].filter((w) => y.has(w)).length;
  return both / Math.max(1, x.size + y.size - both);
}
const inGoal = (part: string | undefined, goal: string) => { const p = bare(part); return p.length > 1 && (/^\{\d+\}$/.test(p) || ` ${bare(goal)} `.includes(` ${p} `)); };

/** may this step be done again without asking, for a goal with this template? */
export function replayable(s: RouteStep, r: Pick<Route, "goal" | "runs">): boolean {
  if (s.name === undefined && s.do !== "open_url" && s.do !== "compute") return false;
  if (!REPLAYS.has(s.do) || FINAL.test(s.name ?? "") || SECRET.test(s.name ?? "")) return false;
  if (s.do === "type" || s.do === "choose") return inGoal(s.text, r.goal); // words the model made up are made up again
  if (s.do === "press_enter") return !FINAL.test(r.goal); // its field is one that was just typed into
  if (s.do === "compute") return !/[\p{L}\p{N}]/u.test((s.text ?? "").replace(/\{\d+\}/g, "")); // every number is one of the goal's
  if (s.do === "open_url") return /\{\d+\}/.test(s.text ?? "") || r.goal.includes((s.text ?? "").toLowerCase().replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, ""));
  return inGoal(s.name, r.goal) || (r.runs >= 2 && !CHANGES.test(r.goal));
}

export class Routes {
  private all: Route[] | undefined;
  constructor(private readonly file: string = ROUTES_FILE) {}

  private load(): Route[] {
    if (!this.all) {
      try { const saved = JSON.parse(readFileSync(this.file, "utf8")); this.all = Array.isArray(saved) ? saved.filter((r) => r && typeof r.goal === "string" && Array.isArray(r.looks)) : []; } catch { this.all = []; }
    }
    return this.all!;
  }
  private save() {
    this.all = this.load().sort((a, b) => b.at - a.at).slice(0, MOST);
    try {
      mkdirSync(dirname(this.file), { recursive: true });
      writeFileSync(`${this.file}.tmp`, JSON.stringify(this.all), { mode: 0o600 });
      renameSync(`${this.file}.tmp`, this.file);
    } catch (e: any) { console.log(`[routes] not saved: ${String(e?.message ?? e).slice(0, 120)}`); }
  }
  find(app: string, goal: string, host: string): Route | undefined {
    return this.load().find((r) => r.app === app && r.goal === goal && r.looks[0]?.host === host);
  }
  similar(app: string, goal: string, host: string): Route | undefined {
    return this.load().filter((r) => r.app === app && r.looks[0]?.host === host && r.goal !== goal)
      .map((r) => ({ r, k: alike(r.goal, goal) })).filter((x) => x.k >= ALIKE).sort((a, b) => b.k - a.k)[0]?.r;
  }
  keep(app: string, goal: string, looks: Look[]) {
    const old = this.find(app, goal, looks[0]!.host);
    const same = old && JSON.stringify(old.looks) === JSON.stringify(looks);
    if (old && same) { old.runs++; old.misses = 0; old.at = Date.now(); }
    else if (old && looks.length > old.looks.length && !old.misses) old.at = Date.now(); // the shorter way stays
    else this.all = [{ app, goal, looks, runs: 1, misses: 0, at: Date.now() }, ...this.load().filter((r) => r !== old)];
    this.save();
  }
  missed(r: Route) {
    if (++r.misses >= 2) this.all = this.load().filter((x) => x !== r);
    this.save();
  }
  start(app: string, goal: string): Trail | undefined { return SECRET.test(goal) ? undefined : new Trail(this, app, goal); }
}

/** one task on its way: what is remembered for it, and what it did */
export class Trail {
  private readonly goal: string;
  private readonly values: string[];
  private readonly looks: Look[] = [];
  private route: Route | undefined;
  private replaying = true;
  /** how many screens were done from memory */
  used = 0;
  constructor(private readonly routes: Routes, private readonly app: string, goal: string) { ({ goal: this.goal, values: this.values } = template(goal)); }

  /** the steps for the screen that shows now, if they are known */
  next(els: AxElement[], seen: Seen): PilotStep[] | undefined {
    if (!this.replaying) return undefined;
    const host = hostOf(els) ?? "";
    if (!this.looks.length) this.route = this.routes.find(this.app, this.goal, host);
    const look = this.route?.looks[this.looks.length];
    const steps = look && look.host === host && look.steps.every((s) => replayable(s, this.route!)) ? look.steps.map((s) => this.onScreen(s, seen)) : [];
    if (steps.length && steps.every((s) => s !== undefined)) { this.used++; return steps as PilotStep[]; }
    this.replaying = false;
    if (look && look.host === host && look.steps.every((s) => replayable(s, this.route!))) this.routes.missed(this.route!); // it should have fitted
    return undefined;
  }
  /** something went otherwise than last time: the model decides from here on */
  leave() { this.replaying = false; }
  /** may `next` know this screen's steps? Asked before the page has settled, and changes nothing */
  mayKnow(els: AxElement[]): boolean {
    if (!this.replaying) return false;
    return !!(this.looks.length ? this.route : this.routes.find(this.app, this.goal, hostOf(els) ?? ""))?.looks[this.looks.length];
  }
  private onScreen(s: RouteStep, seen: Seen): PilotStep | undefined {
    const text = s.text === undefined ? {} : { text: fill(s.text, this.values, s.do === "open_url") };
    if (s.name === undefined) return { do: s.do, ...text };
    const name = fill(s.name, this.values, false);
    const same = [...seen.names].filter(([ref, n]) => bare(n) === bare(name) && seen.refs.get(ref)?.role === s.role);
    if (same.length !== (s.of ?? 1)) return undefined;
    const [ref, shown] = same[s.nth ?? 0]!;
    return { do: s.do, ref, name: shown, ...text };
  }

  /** what a similar goal needed, in one line for the question. Its values are left out, so none can be copied */
  hint(els: AxElement[]): string | undefined {
    if (this.looks.length) return undefined;
    const host = hostOf(els) ?? "";
    const r = this.routes.find(this.app, this.goal, host) ?? this.routes.similar(this.app, this.goal, host);
    if (!r) return undefined;
    const say = (s: RouteStep) => [s.do, s.name && (CHANGES.test(r.goal) && !inGoal(s.name, r.goal) ? `(a ${s.role?.replace(/^AX/, "").toLowerCase()})` : `'${s.name}'`), (s.text ? (inGoal(s.text, r.goal) ? s.text : "(text)") : s.do === "type" || s.do === "choose" ? "(text)" : "")].filter(Boolean).join(" ");
    return `"${r.goal}": ${r.looks.map((l) => l.steps.map(say).join(", ")).join(" → next screen: ")}`.slice(0, 500);
  }

  /** the steps chosen for this screen, whoever chose them */
  did(steps: PilotStep[], els: AxElement[], seen: Seen) {
    this.looks.push({
      host: hostOf(els) ?? "",
      steps: steps.map((s) => {
        const el = s.ref === undefined ? undefined : seen.refs.get(s.ref), name = s.ref === undefined ? undefined : seen.names.get(s.ref);
        const text = s.text === undefined || SECRET.test(name ?? "") ? undefined : mask(s.text, this.values);
        const same = name === undefined ? [] : [...seen.names].filter(([ref, n]) => bare(n) === bare(name) && seen.refs.get(ref)?.role === el?.role).map(([ref]) => ref);
        return {
          do: s.do, ...(name === undefined ? {} : { role: el?.role, name: mask(name, this.values) }), ...(same.length > 1 ? { nth: same.indexOf(s.ref!), of: same.length } : {}),
          ...(text === undefined || ((s.do === "type" || s.do === "choose") && !inGoal(text, this.goal)) ? {} : { text }), // made-up words are not kept
        };
      }),
    });
  }
  /** the goal was reached. `clean`: without a step that failed or changed nothing */
  worked(clean: boolean) { if (clean && this.looks.length) this.routes.keep(this.app, this.goal, this.looks); }
  /** the task ended badly, or its result was refused, after steps from memory */
  failed() { if (this.used && this.route) { this.routes.missed(this.route); this.used = 0; } }
}
