// How a site is searched by address, learned from jobs that worked: "On ikea.com.hk/en search for desk lamp" ended on a page whose
// address held "desk lamp", so the next search there opens such an address at once. In a page out of view this is also the only
// way on sites whose search box has no button: Enter does nothing there. Kept are the site and the address without the words.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { ROUTES_FILE } from "./routes.ts";

const MOST = 300;
const MARK = "{words}";
/** names under which sites take the words; under another name they may be there for another reason */
const ASKS = /^(?:q|k|s|w|wd|kw|query|search|search_query|searchterm|keywords?|what|whatwhere|term|text)$/i;
/** mail and documents: never searched by address */
const PRIVATE = /^(?:mail|docs|drive|calendar|photos|accounts|outlook|studio)\./i;
const bare = (host: string) => host.toLowerCase().replace(/^www\./, "");
const plain = (s: string) => s.replace(/\+/g, " ").replace(/\s+/g, " ").trim().toLowerCase();
const decoded = (s: string) => { try { return decodeURIComponent(s); } catch { return s; } };

/** what a goal searches, and where ("ikea.com.hk/en") */
export interface SiteGoal { host: string; path: string; words: string }
const keyOf = (g: SiteGoal) => bare(g.host) + g.path.toLowerCase();

/** the address with a mark in place of the words, when it is this site's and holds them as what is searched for */
export function pattern(address: string, g: SiteGoal): string | undefined {
  let u: URL;
  try { u = new URL(/^https?:\/\//i.test(address) ? address : `https://${address}`); } catch { return undefined; }
  if (bare(u.hostname) !== bare(g.host) || u.username || u.port || u.pathname.length > 80) return undefined;
  const words = plain(g.words);
  if (words.length < 2 || PRIVATE.test(g.host)) return undefined;
  // only the words are kept of what follows the "?": the rest can be a session or the user's own
  for (const [name, value] of u.searchParams) if (ASKS.test(name) && plain(value) === words) return `https://${g.host}${u.pathname}?${name}=${MARK}`;
  const parts = u.pathname.split("/"), at = parts.findIndex((p) => plain(decoded(p)) === words);
  return at > 0 && /search|find/i.test(parts.slice(0, at).join("/")) ? `https://${g.host}${[...parts.slice(0, at), MARK].join("/")}` : undefined;
}

export class Searches {
  private known?: Record<string, string>;
  constructor(private readonly file = join(dirname(ROUTES_FILE), "searches.json")) {}
  private load(): Record<string, string> {
    if (!this.known) try {
      const read = JSON.parse(readFileSync(this.file, "utf8"));
      this.known = Object.fromEntries(Object.entries(read ?? {}).filter((e): e is [string, string] => typeof e[1] === "string" && e[1].startsWith("https://") && e[1].includes(MARK)));
    } catch { this.known = {}; }
    return this.known!;
  }
  private save(): void {
    try { mkdirSync(dirname(this.file), { recursive: true }); writeFileSync(this.file, JSON.stringify(this.known), { mode: 0o600 }); } catch { /* only a shortcut */ }
  }
  address(g: SiteGoal | undefined): string | undefined {
    return g && this.load()[keyOf(g)]?.replace(MARK, () => encodeURIComponent(g.words.trim()));
  }
  /** a job that searched there worked: one of the addresses it was on may be that of the results */
  learn(g: SiteGoal, addresses: string[]): void {
    if (this.load()[keyOf(g)]) return;
    const found = addresses.map((a) => pattern(a, g)).find(Boolean);
    if (!found) return;
    this.known = Object.fromEntries([[keyOf(g), found], ...Object.entries(this.known!)].slice(0, MOST));
    this.save();
  }
  /** a job that began with the learned address failed: the site is searched by hand again, and may be learned anew */
  forget(g: SiteGoal): void {
    if (!this.load()[keyOf(g)]) return;
    delete this.known![keyOf(g)];
    this.save();
  }
}

/** what this Stage has learned. Set where Stage starts; without it (tests, scripts) nothing is read or kept */
let shared: Searches | undefined;
export const useSearches = (s: Searches | undefined) => { shared = s; };
export const searches = () => shared;
