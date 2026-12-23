// Sites whose links are opened by their address. In a window out of view, a page that a click led to is on some sites never
// described, and is then opened a second time in a new tab (0.5 to 6 s lost). Which sites do that shows only by clicking: the first
// time is remembered here, by the site's name alone. Sites that change their page without loading another one (YouTube,
// Instagram) never get on this list, and there a click is the faster way.
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { ROUTES_FILE } from "./routes.ts";

const MOST = 500;
/** a link that does something is pressed like a button: its address alone may do nothing, or something else */
const DOES = /\b(send|post|submit|delete|remove|discard|buy|pay|order|checkout|add|book|confirm|publish|share|save|download|like|follow|subscribe|unsubscribe|sign (?:in|out|up)|log ?(?:in|out)|cancel|accept|decline|join|leave|vote|play)\b/i;

export class BlankSites {
  private sites?: string[];
  constructor(private readonly file = join(dirname(ROUTES_FILE), "blank-sites.json")) {}
  private load(): string[] {
    if (!this.sites) try { const s = JSON.parse(readFileSync(this.file, "utf8")); this.sites = Array.isArray(s) ? s.filter((x) => typeof x === "string") : []; } catch { this.sites = []; }
    return this.sites!;
  }
  has(host: string | undefined): boolean { return !!host && this.load().includes(host); }
  add(host: string | undefined): void {
    if (!host || this.has(host)) return;
    this.sites = [host, ...this.load()].slice(0, MOST);
    try { mkdirSync(dirname(this.file), { recursive: true }); writeFileSync(this.file, JSON.stringify(this.sites), { mode: 0o600 }); } catch { /* only a shortcut */ }
  }
}

/** the address to open instead of pressing this link, or undefined: press it */
export function linkAddress(link: { label: string; url?: string; page?: string }): string | undefined {
  if (!link.url || !/^https?:\/\//i.test(link.url) || DOES.test(link.label)) return undefined;
  const bare = (u?: string) => u?.replace(/#.*$/, "");
  return bare(link.url) === bare(link.page) ? undefined : link.url; // a link within the page, or one that only runs a script
}
