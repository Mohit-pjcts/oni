// What ties the conversation to the city. The transcript publishes each turn's steps ("stops"); the city draws the followed turn's
// route and a leader from the live line to its place. A module, not React state: it changes on hover and several times a turn,
// and must outlive both sides (the conversation stays mounted when the city is closed).
import { shortTool } from "@/lib/stream";

/** Where a step happened: notes by path or title, or the tool that was used. */
export interface Place { notes: string[]; tool: string }
export interface Stop { key: string; n: number; place: Place; status: "pending" | "ok" | "error" }
interface Route { id: number; stops: Stop[]; running: boolean }

const routes = new Map<number, Route>();
const listeners = new Set<() => void>();
let latest: number | null = null, lit: string | null = null, space: string | null = null, pick: ((space: string) => void) | null = null;
const tell = () => listeners.forEach((f) => f());

export const cityLink = {
  subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
  publish(r: Route) {
    const old = routes.get(r.id);
    if (old && old.running === r.running && old.stops.length === r.stops.length && old.stops.every((s, i) => s.key === r.stops[i].key && s.status === r.stops[i].status)) return;
    routes.set(r.id, r);
    // Follow the turn that moved last; when nothing runs, the newest turn that went anywhere.
    if (r.running && r.stops.length) latest = r.id;
    else if (latest === null || (!routes.get(latest)?.running && r.id > latest && r.stops.length)) latest = r.id;
    tell();
  },
  /** The step under the pointer or keyboard focus, or opened: the leader goes there. */
  light(key: string | null) { if (key !== lit) { lit = key; tell(); } },
  setSpace(s: string | null) { if (s !== space) { space = s; tell(); } },
  onPick(fn: ((space: string) => void) | null) { pick = fn; },
  pick(s: string) { pick?.(s); },
  /** A different filter shows other turns: forget the routes of those no longer on screen. */
  reset() { routes.clear(); latest = null; lit = null; tell(); },
  read() {
    const from = lit ? [...routes.values()].find((r) => r.stops.some((s) => s.key === lit)) : undefined;
    return { route: from ?? (latest === null ? null : routes.get(latest) ?? null), lit, space };
  },
};

export const HIT = /^- (.+?\.md)(?: › | \(related|: |$)/gm;

export function placeOf(name: string, input: unknown, text: string, agent: string | null): Place {
  const short = shortTool(name).split(":").pop()!, f = (input && typeof input === "object" ? input : {}) as Record<string, unknown>;
  const s = (k: string) => (typeof f[k] === "string" ? (f[k] as string) : "");
  let notes: string[] = [];
  if (short === "search_vault") notes = [...new Set([...text.matchAll(HIT)].map((m) => m[1]))].slice(0, 6);
  else if (/vault_note$|^vault_writeback$/.test(short)) notes = [text.match(/^\[([^\]\n]+\.md)\]/)?.[1] ?? (s("note") || s("title"))].filter(Boolean);
  else if (/^(Read|Write|Edit|MultiEdit)$/.test(short) && s("file_path").endsWith(".md")) notes = [s("file_path")];
  return { notes, tool: agent && /^(WebSearch|WebFetch|web_page|web_news|web_papers)$/.test(short) ? `researcher:${short}` : /^(Agent|Task)$/.test(short) ? "researcher" : name };
}
