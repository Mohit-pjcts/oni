// Live mode: Stage works WHILE the user is speaking. The words arrive as they are recognised; every finished instruction is
// carried out at once, the unfinished end of the sentence is left alone until its words are there, and later words can
// correct earlier ones ("no, the other one"). One session runs from the first word until everything said is done.
// This file holds the words: who has heard what, when the next ones are worth acting on, and the plain commands that need
// no model at all ("open Notes", "scroll down", "click Reply"). The loop does the work, with the same safety rules.
import { KNOWN_SITES, sendIntent } from "./compile.ts";

/** the user stopped in the middle or at the end of a sentence for this long: what was said is ready to act on */
export const PAUSE_MS = 350;
const CHANGE_OF_MIND = /\b(no|nope|wait|stop|actually|instead|not that|never mind|sorry|i mean|rather|undo)\b/i;
/** a sentence that breaks off here is not an instruction yet: "open", "click on the", "and then" */
const HANGING = /(?:^|\s)(?:and|then|and then|to|the|a|an|my|on|in|at|for|with|of|open|click|click on|press|type|write|go|go to|search|search for|find|send|say|saying|called|that says|select|choose|scroll|play|put|add|visit|times|plus|minus|divided by|multiplied by|divided|multiplied|over|by|from|percent of|tick|untick|check|work out|calculate|compute|fill in|fill|first|second|third|next|last|other|this|that|is|no|wait|no wait|now|okay|please)[\s,]*$/i;

const flat = (s: string) => s.replace(/\s+/g, " ").trim();

/** what speech recognition writes for some spoken words ("work out 317 times 26" arrives as "workout 317×26") */
const spoken = (s: string) => flat(s
  .replace(/\bworkout(?=\s+(?:\d|the\b|what\b|how\b))/gi, "work out")
  .replace(/(\d)\s*[×✕]\s*(?=\d|$)/g, "$1 times ").replace(/(\d)\s*÷\s*(?=\d|$)/g, "$1 divided by ")
  .replace(/(\d)\s*[+＋]\s*(?=\d|$)/g, "$1 plus ").replace(/(\d)\s*[−–]\s*(?=\d|$)/g, "$1 minus "));

export class LiveTalk {
  private words = "";
  private ended = false;
  private heardAt = 0; // when the last new word arrived
  private seen = 0; // how many characters the agent has acted on (or looked at)
  private waiting = new Set<() => void>();
  readonly startedAt = performance.now();
  endedAt = 0;

  get text() { return this.words; }
  /** the user has let go of the key: no more words will come */
  get final() { return this.ended; }
  /** the words the agent has not looked at yet */
  get fresh() { return flat(this.words.slice(this.seen)); }

  /** the whole transcript so far, each time it grows or is corrected (speech recognition rewrites its last words) */
  hear(text: string, final = false) {
    const t = spoken(text);
    if (t !== this.words) {
      // rewritten earlier than what was acted on: everything from there on is new again
      let same = 0;
      while (same < t.length && same < this.words.length && t[same]!.toLowerCase() === this.words[same]!.toLowerCase()) same++;
      if (same < this.seen) this.seen = t.lastIndexOf(" ", same) + 1;
      this.words = t;
      this.heardAt = performance.now();
    }
    if (final && !this.ended) { this.ended = true; this.endedAt = performance.now(); }
    for (const w of [...this.waiting]) w();
  }

  /** the agent has read everything up to here */
  markSeen(upTo = this.words.length) { this.seen = Math.min(upTo, this.words.length); }

  /** how long the user has been quiet */
  get quietMs() { return performance.now() - this.heardAt; }

  /** the unread words change or stop what was asked before: a plan made from the old words must not be finished */
  get changedMind() { return CHANGE_OF_MIND.test(this.fresh); }

  /** there is something new that can be acted on: whole words, not breaking off in the middle of an instruction, after a short pause */
  private get ready() {
    if (this.ended) return true;
    // the next order has begun, so the one before it is complete: no pause is needed (people rarely pause between two)
    const one = firstOrder(this.fresh);
    if (one.more && !HANGING.test(one.order) && performance.now() - this.heardAt >= 60) return true;
    return !!this.fresh && !HANGING.test(this.fresh) && performance.now() - this.heardAt >= PAUSE_MS;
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

/** words that point at a place instead of naming a control: only the pilot can work those out */
const VAGUE = /\b(first|second|third|last|other|next|previous|next to|under|above|below|and|then|it|that|this|one)\b/i;
const LEAD = /^(?:(?:and|then|now|okay|ok|please|next|also|so|um|uh|can you|could you)[\s,]+)*/i;

/** where one spoken order ends and the next begins: "open Safari and go to …", "click Travel, then scroll down". Only before
 *  a word that starts an order, so "click Save and Close" stays one name */
const NEXT_ORDER = /[\s,.;]+(?:(?:and then|and|then|now|next|after that)[\s,]+)+(?=(?:open|go|click|press|tap|type|scroll|tick|untick|check|uncheck|select|choose|search|look|find|play|write|switch|launch|work|calculate|compute|add|fill|tell|show|put|set|turn|make|send)\b)/i;
/** the first order in some words, and how many characters it takes up */
export function firstOrder(words: string): { order: string; length: number; more: boolean } {
  // an address ends at its first space: "go to example.com/list tick the first one"
  const site = words.match(/^((?:\W*(?:and|then|now|next|okay|please)\b[\s,]*)*(?:open|go to|visit)\s+(?:https?:\/\/)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:\/\S*)?)[\s,]+(?=\S)/i);
  if (site) return { order: site[1]!, length: site[0].length, more: true };
  const m = words.replace(LEAD, (x) => " ".repeat(x.length)).match(NEXT_ORDER);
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
  const search = w.match(/^search(?: this site| here)?(?: for)?\s+(?!(?:the web|google|online|on)\b)(.{2,80})$/i)?.[1];
  if (search && !/\b(on|in) \w+$/i.test(search)) return { do: "search", words: search };
  const open = w.match(/^(?:open|open up|launch|start|switch to|go to|bring up|show me)\s+(?:the\s+)?(.+?)(?:\s+(?:app|website|site))?$/i)?.[1];
  if (open) {
    const found = app(open);
    if (found) return { do: "open_app", app: found };
    const site = open.replace(/\s*(?:dot|\.)\s*(com|org|net|io|ai|hk|co|dev|app)\b/gi, ".$1").trim();
    if (!/\s/.test(site) && /^(?:https?:\/\/)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:\/\S*)?$/i.test(site)) return { do: "open_url", url: /^https?:/i.test(site) ? site : `https://${site}` };
    if (open.split(" ").length <= 2) {
      const known = KNOWN_SITES.find(([re]) => { const m = open.match(re); return m && m[0].length === open.length; })?.[1];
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

const STARTS = /^(?:open(?: up)?|launch|start|switch to|go to|go back|bring up|visit|click|tap|press|hit|scroll|tick|untick|uncheck|select|type)\b\s*(\S+)?/i;
const NOT_THE_SCREEN = /^(?:a|an|the|my)?\s*(?:timer|reminder|alarm|conversation|chat|thread|new chat|project)\b/i;
/**
 * The words so far are an order for this computer's screen, so the agents start now, while the user is still speaking.
 * Everything else (a question, a reminder, an email) waits for the whole sentence and goes to Oni, as it always did.
 */
export function startsLive(words: string): boolean {
  const w = flat(words).replace(LEAD, "");
  const m = w.match(STARTS);
  if (!m) return false;
  if (/^(?:go back|scroll)/i.test(w)) return true;
  if (!m[1]) return false; // "open": open what?
  return !NOT_THE_SCREEN.test(w.slice(m[0].length - m[1].length)) && !HANGING.test(w);
}
