// Live mode: Stage works WHILE the user is speaking. The words arrive as they are recognised; every finished instruction is
// carried out at once, the unfinished end of the sentence is left alone until its words are there, and later words can
// correct earlier ones ("no, the other one"). One session runs from the first word until everything said is done.
// This file holds the words: who has heard what, when the next ones are worth acting on, and the plain commands that need
// no model at all ("open Notes", "scroll down", "click Reply"). The loop does the work, with the same safety rules.
import { KNOWN_SITES, sendIntent } from "./compile.ts";

/** the user stopped in the middle or at the end of a sentence for this long: what was said is ready to act on */
export const PAUSE_MS = 350;
/** the same, measured on the sound itself: the words come a few tenths of a second after it */
const SILENT_MS = 600;
/** a number is often not finished yet: "three hundred" … "and seventeen" (live: 317 times 27 was worked out as 47 times 20) */
const NUMBER_MS = 1000;
const NUMBER_LAST = /(?:\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|\w+teen|\w+ty|eleven|twelve|hundred|thousand|million|point))\W*$/i;
const CHANGE_OF_MIND = /\b(no|nope|wait|stop|actually|instead|not that|never mind|sorry|i mean|rather|undo)\b/i;
/** a sentence that breaks off here is not an instruction yet: "open", "click on the", "and then" */
const HANGING = /(?:^|\s)(?:and|then|and then|to|the|a|an|my|on|in|at|for|with|of|open|click|click on|press|type|write|go|go to|search|search for|search up|look|look up|look for|find|send|say|saying|called|that says|select|choose|scroll|play|put|add|visit|times|plus|minus|divided by|multiplied by|divided|multiplied|over|by|from|percent of|tick|untick|check|work out|workout|tell me|show me|how|how many|how much|what|which|who|subtract|divide|multiply|calculate|compute|fill in|fill|first|second|third|next|last|other|this|that|is|no|wait|no wait|now|okay|please)[\s,.]*$|-$/i;

const flat = (s: string) => s.replace(/\s+/g, " ").trim();

/** what speech recognition writes for some spoken words ("work out 317 times 26" arrives as "workout 317×26") */
const spoken = (s: string) => flat(digits(s)
  .replace(/\bworkout(?=\s+(?:\d|the\b|what\b|how\b))/gi, "work out")
  .replace(/(\d)\s*[×✕]\s*(?=\d|$)/g, "$1 times ").replace(/(\d)\s*÷\s*(?=\d|$)/g, "$1 divided by ")
  .replace(/(\d)\s*[+＋]\s*(?=\d|$)/g, "$1 plus ").replace(/(\d)\s*[−–]\s*(?=\d|$)/g, "$1 minus "));

const ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(" ");
const TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split(" ");
/** the words with where each one ends, written one way: "Work out three hundred and seventeen," is the same as "workout 317" */
function canon(text: string): { w: string; end: number; from?: number }[] {
  const out: { w: string; end: number; from?: number }[] = [];
  let num: { total: number; now: number; end: number; from: number } | undefined;
  const flush = () => { if (num) out.push({ w: String(num.total + num.now), end: num.end, from: num.from }); num = undefined; };
  for (const m of text.toLowerCase().matchAll(/[\p{L}\p{N}']+(?:[.,]\d+)*/gu)) {
    const w = m[0].replace(/(\d),(?=\d)/g, "$1"), end = m.index! + m[0].length;
    const one = ONES.indexOf(w), ten = TENS.indexOf(w);
    if (one >= 0) { if (num && num.now % 10 === 0 && one < 10 && num.now % 100 !== 10) { num.now += one; num.end = end; } else if (num && num.now % 100 === 0) { num.now += one; num.end = end; } else { flush(); num = { total: 0, now: one, end, from: m.index! }; } }
    else if (ten >= 0) { if (num && num.now % 100 === 0) { num.now += (ten + 2) * 10; num.end = end; } else { flush(); num = { total: 0, now: (ten + 2) * 10, end, from: m.index! }; } }
    else if (num && w === "hundred") { num.now *= 100; num.end = end; }
    else if (num && w === "thousand") { num.total += num.now * 1000; num.now = 0; num.end = end; }
    else if (num && w === "and" && num.now % 100 === 0 && /^\W*(?:\p{L}+)/u.test(text.slice(end)) && [...ONES, ...TENS].includes(text.slice(end).match(/\p{L}+/u)?.[0]?.toLowerCase() ?? "")) continue;
    else { flush(); if (w === "workout") out.push({ w: "work", end }, { w: "out", end }); else out.push({ w, end }); }
  }
  flush();
  return out;
}

/** a sum said in words, in digits ("three hundred and seventeen times twenty-six"): the calculator is worked by code, which reads those */
function digits(text: string): string {
  if (!/\b(?:times|plus|minus|divided by|multiplied by|subtract|percent)\b/i.test(text)) return text;
  let out = text;
  for (const { w, end, from } of canon(text).reverse()) if (from !== undefined) out = out.slice(0, from) + w + out.slice(end);
  return out;
}

export class LiveTalk {
  private words = "";
  private base = ""; // what earlier holds said, when the user goes on while the job still runs
  private ended = false;
  private last = false;
  private heardAt = 0; // when the last new word arrived
  private soundAt?: number; // when the voice was last heard; undefined: only the words are known
  private seen = 0; // how many characters the agent has acted on (or looked at)
  private waiting = new Set<() => void>();
  readonly startedAt = performance.now();
  endedAt = 0;

  get text() { return this.words; }
  /** the user has let go of the key: no more words will come */
  get final() { return this.ended; }
  /** the words the agent has not looked at yet */
  get fresh() { return flat(this.words.slice(this.seen)).replace(/^[\s.,;!?]+/, ""); }

  /** the whole transcript so far, each time it grows or is corrected (speech recognition rewrites its last words) */
  hear(text: string, final = false) {
    const t = flat(`${this.base} ${spoken(text)}`);
    if (t !== this.words) {
      // rewritten earlier than what was acted on: everything from there on is new again. Only written in another way (a comma,
      // "317" for "three hundred and seventeen") is not: that would be done twice
      const was = canon(this.words.slice(0, this.seen)), now = canon(t);
      let same = 0;
      while (same < was.length && same < now.length && was[same]!.w === now[same]!.w) same++;
      this.seen = same ? now[same - 1]!.end : 0;
      this.words = t;
      this.heardAt = performance.now();
    }
    if (final && !this.ended) { this.ended = true; this.endedAt = performance.now(); }
    for (const w of [...this.waiting]) w();
  }

  /** nothing more will be said */
  end() { if (!this.ended) { this.ended = true; this.endedAt = performance.now(); } for (const w of [...this.waiting]) w(); }

  /** the user speaks again while the job of the last words still runs: it is one conversation */
  reopen() {
    this.base = this.words && !/[.!?]$/.test(this.words) ? `${this.words}.` : this.words;
    this.words = this.base;
    this.ended = this.last = false;
    this.soundAt = undefined;
  }

  /** a piece of sound arrived: is there a voice in it? */
  sound(loud: boolean) { if (loud || this.soundAt === undefined) this.soundAt = performance.now(); }

  /** the keys were let go, and the last words are still being written out: nothing more is started until they are here */
  closing() { this.last = true; }

  /** the agent has read everything up to here */
  markSeen(upTo = this.words.length) { this.seen = Math.min(upTo, this.words.length); }

  /** how long the user has been quiet */
  get quietMs() { return performance.now() - this.heardAt; }

  /** the unread words change or stop what was asked before: a plan made from the old words must not be finished */
  get changedMind() { return CHANGE_OF_MIND.test(this.fresh); }

  /** there is something new that can be acted on: whole words, not breaking off in the middle of an instruction, after a short pause */
  private get ready() {
    if (this.ended) return true;
    if (this.last) return false;
    // the next order has begun, so the one before it is complete: no pause is needed (people rarely pause between two)
    const one = firstOrder(this.fresh);
    if (one.more && !HANGING.test(one.order) && performance.now() - this.heardAt >= 60) return true;
    if (!this.fresh || HANGING.test(this.fresh)) return false;
    const number = NUMBER_LAST.test(this.fresh);
    if (this.soundAt === undefined) return performance.now() - this.heardAt >= (number ? NUMBER_MS : PAUSE_MS);
    return performance.now() - this.soundAt >= (number ? NUMBER_MS : SILENT_MS) && performance.now() - this.heardAt >= 200;
  }

  /** wait for new words worth acting on. false: the user has finished and there is nothing new; or the session was stopped */
  async next(signal: AbortSignal): Promise<boolean> {
    while (!signal.aborted) {
      if (this.ready) return !!this.fresh;
      await new Promise<void>((resolve) => {
        const done = () => { clearTimeout(t); this.waiting.delete(done); signal.removeEventListener("abort", done); resolve(); };
        const t = setTimeout(done, this.fresh ? 60 : 1000);
        this.waiting.add(done);
        signal.addEventListener("abort", done, { once: true });
      });
    }
    return false;
  }

  /** wait until the user has finished speaking (a message is only sent once its whole sentence was heard) */
  async whole(signal: AbortSignal): Promise<void> {
    while (!this.ended && !signal.aborted) {
      await new Promise<void>((resolve) => {
        const done = () => { clearTimeout(t); this.waiting.delete(done); resolve(); };
        const t = setTimeout(done, 250);
        this.waiting.add(done);
      });
    }
  }
}

/** an e-mail is always confirmed by the user first, and that is Oni's job: live mode never sends one */
export const isEmailSend = (goal: string) => /\b(e-?mails?|gmail|outlook)\b/i.test(goal) && sendIntent(goal);

export type Plain =
  | { do: "open_app"; app: string }
  | { do: "open_url"; url: string }
  | { do: "scroll_down" | "scroll_up" | "press_enter" | "press_escape" | "back" }
  | { do: "search"; words: string }
  | { do: "click"; name: string };

/** sites people name without an address (an installed app of that name goes first) */
const SITES: Record<string, string> = {
  instagram: "https://www.instagram.com", wikipedia: "https://www.wikipedia.org", google: "https://www.google.com", reddit: "https://www.reddit.com",
  twitter: "https://x.com", linkedin: "https://www.linkedin.com", facebook: "https://www.facebook.com", tiktok: "https://www.tiktok.com",
  twitch: "https://www.twitch.tv", amazon: "https://www.amazon.com", netflix: "https://www.netflix.com", spotify: "https://open.spotify.com",
  "google maps": "https://www.google.com/maps",
};

/** words that point at a place instead of naming a control: only the pilot can work those out */
const VAGUE = /\b(first|second|third|last|other|next|previous|next to|under|above|below|and|then|it|that|this|one)\b/i;
const LEAD = /^(?:(?:and|then|now|okay|ok|please|next|also|so|um|uh|can you|could you|wait|no|sorry|actually|i mean)[\s,.]+)*/i;

/** where one spoken order ends and the next begins: "open Safari and go to …", "click Travel, then scroll down". Only before
 *  a word that starts an order, so "click Save and Close" stays one name */
const NEXT_ORDER = /(?:[\s,.;]+(?:(?:and then|and|then|now|next|after that|wait|no|sorry|actually|i mean|never mind)[\s,.]+)+|[,.;!?]\s+)(?=(?:open|go|click|press|tap|type|scroll|tick|untick|check|uncheck|select|choose|search|look|find|play|write|switch|launch|work|calculate|compute|add|fill|tell|show|put|set|turn|make|send)\b)/i;
/** what sort of order it is, to tell what a correction replaces */
const kindOf = (order: string) => {
  const w = order.replace(LEAD, "").toLowerCase();
  return /^(?:search|look|find)\b/.test(w) ? "search" : /^(?:open|go to|visit|launch|switch)\b/.test(w) ? "open" : w.match(/^\w+/)?.[0];
};
/** the first order in some words, and how many characters it takes up */
export function firstOrder(words: string): { order: string; length: number; more: boolean } {
  // an address ends at its first space: "go to example.com/list tick the first one"
  const site = words.match(/^((?:\W*(?:and|then|now|next|okay|please)\b[\s,]*)*(?:open|go to|visit)\s+(?:https?:\/\/)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:\/\S*)?)[\s,]+(?=\S)/i);
  if (site) return { order: site[1]!, length: site[0].length, more: true };
  let m = words.replace(LEAD, (x) => " ".repeat(x.length)).match(NEXT_ORDER);
  // a comma alone does not end a text that is being dictated: "type hello, open the door"
  if (m && !/[a-z]/i.test(m[0]) && /\b(?:type|write|send|say|saying|says|reply)\b/i.test(words.slice(0, m.index))) m = null;
  // "look up A. Wait, no. Look up B": only B is wanted. A correction of another kind is for the pilot to understand
  if (m && /\b(?:wait|no|sorry|actually|i mean|never mind)\b/i.test(m[0])) {
    const end = m.index! + m[0].length, kind = kindOf(words.slice(0, m.index));
    const after = firstOrder(words.slice(end));
    if (!kind || kind !== kindOf(after.order)) return { order: words, length: words.length, more: false };
    return { order: after.order, length: end + after.length, more: after.more };
  }
  return m ? { order: words.slice(0, m.index), length: m.index! + m[0].length, more: true } : { order: words, length: words.length, more: false };
}

/**
 * The commands that mean exactly one thing, read without a model (~0 ms instead of ~1.2 s). Only when the unread words are
 * that one command and nothing else; anything longer or less clear is the pilot's. `app` names an installed app exactly.
 */
export function plainCommand(words: string, app: (name: string) => string | undefined): Plain | undefined {
  const w = flat(words).replace(LEAD, "").replace(/[\s.,!?]+$/, "").replace(/[\s,]+(?:please|and|then|and then)$/i, "");
  if (/^scroll (?:down|further)(?: (?:a (?:bit|little)|more))?$/i.test(w)) return { do: "scroll_down" };
  if (/^scroll (?:back )?up(?: (?:a (?:bit|little)|more))?$/i.test(w)) return { do: "scroll_up" };
  if (/^(?:press|hit) (?:enter|return)$/i.test(w)) return { do: "press_enter" };
  if (/^(?:press|hit) escape$/i.test(w)) return { do: "press_escape" };
  if (/^go back(?: (?:a|one) page)?$/i.test(w)) return { do: "back" };
  const search = w.match(/^(?:search(?: this site| here)?(?: for| up)?|look up|look for)\s+(?!(?:the web|google|online|on)\b)(.{2,80})$/i)?.[1];
  if (search && !/\b(on|in) \w+$/i.test(search)) return { do: "search", words: search };
  const open = w.match(/^(?:open|open up|launch|start|switch to|go to|bring up|show me)\s+(?:the\s+)?(.+?)(?:\s+(?:app|website|site))?$/i)?.[1];
  if (open) {
    const found = app(open);
    if (found) return { do: "open_app", app: found };
    const site = open.replace(/\s*(?:dot|\.)\s*(com|org|net|io|ai|hk|co|dev|app)\b/gi, ".$1").trim();
    if (!/\s/.test(site) && /^(?:https?:\/\/)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:\/\S*)?$/i.test(site)) return { do: "open_url", url: /^https?:/i.test(site) ? site : `https://${site}` };
    if (open.split(" ").length <= 2) {
      const known = KNOWN_SITES.find(([re]) => { const m = open.match(re); return m && m[0].length === open.length; })?.[1] ?? SITES[open.toLowerCase()];
      if (known) return { do: "open_url", url: known };
    }
  }
  const click = w.match(/^(?:click|press|tap)(?: on)?\s+(?:the\s+)?(.+?)(?:\s+(?:button|link|tab))?$/i)?.[1];
  // "open the travel category": something on the page with that name (the caller looks; nothing there = the pilot decides)
  const thing = open?.match(/^(.+?)\s+(?:category|section|page|link|tab|article|menu|button)$/i)?.[1];
  if (thing && thing.length <= 60 && !VAGUE.test(thing)) return { do: "click", name: thing };
  if (click && click.length <= 60 && !VAGUE.test(click)) return { do: "click", name: click };
  return undefined;
}

/** the last order in some words: a sum whose first half was already looked at is still read as one sum */
export function lastOrder(words: string): string {
  let rest = words;
  for (let one = firstOrder(rest); one.more; one = firstOrder(rest)) rest = rest.slice(one.length);
  return rest;
}

/** said while a job runs: it goes on with that job. A question about something else goes to Oni */
export const goesOnWith = (words: string) =>
  startsLive(words, true) || /^\W*(?:no|nope|wait|actually|instead|not|then|and|now|also|sorry|i mean|undo|play|write|say|send|add|choose|pick|find|tell me|read|how many|which)\b/i.test(words);

const STARTS = /^(?:open(?: up)?|launch|start|switch to|go to|go back|bring up|visit|click|tap|press|hit|scroll|tick|untick|uncheck|select|type)\b\s*(\S+)?/i;
const NOT_THE_SCREEN = /^(?:a|an|the|my)?\s*(?:timer|reminder|alarm|conversation|chat|thread|new chat|project)\b/i;
/**
 * The words so far are an order for this computer's screen, so the agents start now, while the user is still speaking.
 * Everything else (a question, a reminder, an email) waits for the whole sentence and goes to Oni, as it always did.
 */
export function startsLive(words: string, /** the user was just working in the browser this way */ goesOn = false): boolean {
  const w = flat(words).replace(LEAD, "");
  if (goesOn && /^(?:search|look up|look for|play)\s+\S/i.test(w)) return !HANGING.test(w) && !/\b(?:my|calendar|notes?|e-?mails?|vault)\b/i.test(w);
  const m = w.match(STARTS);
  if (!m) return false;
  if (/^(?:go back|scroll)/i.test(w)) return true;
  if (!m[1]) return false; // "open": open what?
  return !NOT_THE_SCREEN.test(w.slice(m[0].length - m[1].length)) && !HANGING.test(w);
}
