// The helper the loop works with: code first, Oni for the rest.
//   plan    -> compilers in code (compile.ts), then a plan cache; Oni plans only when the loop says why it is needed
//   verify  -> what code can tell for certain; else Oni reads the screen, and its answer must stand there (groundedIn)
//   write   -> the text the user gave; Oni when there are several to choose from or it has to be written
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Helper, Item, PlanStep } from "./contracts.ts";
import { asksQuestion, compilePlan, explicitText, FIND_FIELD, goalValues, MESSAGE_FIELD, mustCompute } from "./compile.ts";
import { OniBrain, OniHelper } from "./decide.ts";
import { pilot } from "./pilot.ts";
import { joinFragments, TEXT_INPUT } from "./perceive.ts";

const CACHE = join(import.meta.dir, "..", "runs", "plan-cache.json");
const norm = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

export interface HelperStats { compiled: number; cached: number; asked: number; none: number }
/** where a plan came from. Returned with EACH plan: parallel agents share one helper, so a shared "last source" field
 *  would let another agent's plan call decide this agent's mode */
export type PlanSource = "compiled" | "cached" | "llm" | "none";

const FILLER_WORDS = new Set(["the", "and", "are", "was", "were", "has", "have", "its", "it's", "this", "that", "with", "for", "from", "about", "approximately", "around", "roughly", "shown", "shows", "screen", "made", "makes", "maker", "developer", "developed", "called", "named", "answer", "which", "there", "one", "app", "application"]);
const answerWords = (s: string) => s.toLowerCase().replace(/,(?=\d{3})/g, "").match(/[\p{L}\p{N}][\p{L}\p{N}.]*/gu)?.map((w) => w.replace(/\.$/, "")) ?? [];

/**
 * An LLM's answer to a question must be READ off the screen: at least half of its answer words (beyond the question's
 * own words) have to be there. The prompt already says "only the text visible", and still, live, the App Store tie-break
 * answered "Apple makes Xcode" because "the official Xcode app is made by Apple", with no "Apple" anywhere on screen.
 */
export function groundedIn(answer: string, goal: string, screen: string[], items: Item[]): boolean {
  const asked = new Set(answerWords(goal));
  const key = answerWords(answer).filter((w) => !asked.has(w) && !FILLER_WORDS.has(w) && (w.length >= 3 || /\d/.test(w)));
  if (!key.length) return true;
  const seen = new Set(answerWords([...screen, ...items.map((i) => `${i.text} ${i.value ?? ""}`)].join(" ")));
  return key.filter((w) => seen.has(w)).length / key.length >= 0.5;
}

export class CodeFirstHelper implements Helper {
  readonly stats: HelperStats = { compiled: 0, cached: 0, asked: 0, none: 0 };
  readonly canEscalate = true;
  readonly pilot = pilot;

  constructor(private oni: OniHelper = new OniHelper(), private brain = new OniBrain()) {}

  readPicture(goal: string, png: string) { this.stats.asked++; return this.oni.readPicture(goal, png); }

  // ---------- plans ----------
  private cache(): Record<string, PlanStep[]> {
    try { return existsSync(CACHE) ? JSON.parse(readFileSync(CACHE, "utf8")) : {}; } catch { return {}; }
  }
  /** remember a plan for the same app + goal. The loop no longer calls this: the only LLM plans are mid-task re-plans
   *  made from window text (an injected plan would become permanent once it "verified"). Kept for hand-made entries. */
  remember(app: string, goal: string, steps: PlanStep[]) {
    if (!steps.length) return;
    const c = this.cache();
    c[`${app}::${norm(goal)}`] = steps;
    try { writeFileSync(CACHE, JSON.stringify(c, null, 1)); } catch { /* cache is optional */ }
  }

  async plan(goal: string, app: string, screen: string[], items: Item[], why?: string, files?: string[]): Promise<{ steps: PlanStep[]; costUsd: number; ms: number; source: PlanSource }> {
    const t0 = performance.now();
    if (!why) {
      const compiled = compilePlan(app, goal, items, files);
      if (compiled) { this.stats.compiled++; return { steps: compiled, costUsd: 0, ms: Math.round(performance.now() - t0), source: "compiled" }; }
      const cached = this.cache()[`${app}::${norm(goal)}`];
      if (cached) { this.stats.cached++; return { steps: cached, costUsd: 0, ms: Math.round(performance.now() - t0), source: "cached" }; }
    }
    // no compiler and nothing remembered: the pilot looks screen by screen. A whole plan is asked for only with a reason (why)
    if (why) {
      this.stats.asked++;
      return { ...(await this.oni.plan(goal, app, screen, items, why, files)), source: "llm" };
    }
    this.stats.none++;
    return { steps: [], costUsd: 0, ms: 0, source: "none" };
  }

  // ---------- text ----------
  async writeText(goal: string, field: Item, screen: string[], previous: string[]) {
    // the goal may give several values ("message Sohan "hi"": a name and a message): which one goes into THIS field
    // is a decision (a search or recipient field wants the name, a message field the text), not "the first quote"
    // (only quoted text and the names the goal asks to reach count: "a packing list for Tokyo" is not a value to type)
    const { quoted, targets } = goalValues(goal);
    // what the field is for decides first: a message field never gets the name of who to reach, a search /
    // recipient field gets that name
    const isMessage = MESSAGE_FIELD.test(field.text) && !FIND_FIELD.test(field.text);
    const isFind = FIND_FIELD.test(field.text) || field.role === "AXSearchField";
    if (isFind && targets.length === 1) return { text: targets[0]!, costUsd: 0, ms: 0 };
    const values = isMessage ? quoted : [...new Set([...quoted, ...targets])];
    if (isMessage && values.length === 1) return { text: values[0]!, costUsd: 0, ms: 0 };
    if (values.length > 1 || (values.length === 1 && targets.length === 1)) {
      const options: Record<string, string> = Object.fromEntries(values.map((v, i) => [String(i), v]));
      options.none = "none of these: something else has to be written here";
      this.stats.asked++;
      const c = await this.brain.choose(`Which value should be typed into the field "${field.text}"?`, options, { goal, field: field.text, field_kind: field.role.replace(/^AX/, ""), already_done: previous.slice(-6) }).catch(() => undefined);
      if (c && c.choice !== "none" && c.confidence >= 0.5) return { text: values[Number(c.choice)]!, costUsd: 0, ms: c.ms };
      if (c && c.confidence >= 0.5) { this.stats.asked++; return { ...(await this.oni.writeText(goal, field, screen, previous)), llm: true }; }
    }
    const t = explicitText(goal);
    if (t) return { text: t, costUsd: 0, ms: 0 };
    // creative text (nothing given by the user) genuinely needs a language model
    this.stats.asked++;
    return { ...(await this.oni.writeText(goal, field, screen, previous)), llm: true };
  }

  /** Oni's verdict, with an answer to a question held to the screen (groundedIn) */
  private async read(goal: string, screen: string[], items: Item[], before?: string[]) {
    const v = await this.oni.verify(goal, screen, items, before);
    if (v.achieved && asksQuestion(goal) && !groundedIn(v.answer, goal, screen, items)) {
      return { ...v, achieved: false, answer: "", reason: `the answer "${v.answer.slice(0, 60)}" is not on the screen (not read off it)` };
    }
    return v;
  }

  // ---------- "done?" ----------
  async verify(goal: string, screen: string[], items: Item[], before?: string[], opts?: { acted?: boolean }) {
    const t0 = performance.now();
    const was = new Set(before ?? []);
    const fresh = screen.filter((l) => !was.has(l));

    // a computation must be DONE in this task: an old result left on screen is not an answer
    if (mustCompute(goal) && !opts?.acted) {
      return { achieved: false, answer: "", reason: "nothing has been computed in this task yet: the result on screen is from BEFORE this task, so redo the whole task from the start (clear first)", costUsd: 0, ms: Math.round(performance.now() - t0) };
    }
    // a question: read the answer off the screen
    if (asksQuestion(goal)) {
      screen = joinFragments(screen); // "… starts every night at" + "8:00 p.m. sharp"
      // what a text field holds is what was typed into it (by the agent, or left over), never the answer: live, a search
      // box's leftover sentence was picked as "the weather in Tokyo"
      const echoes = items
        .filter((i) => TEXT_INPUT.has(i.role) && (i.value ?? "").trim().length >= 4)
        .map((i) => i.value!.replace(/\s+/g, " ").trim().slice(0, 40).toLowerCase());
      const echo = (l: string) => echoes.some((e) => l.replace(/\s+/g, " ").trim().toLowerCase().startsWith(e));
      // "what does X mean": a dictionary entry's first sense, the first real sentence after its part of speech. The sense
      // rarely repeats the word itself, so ranking lines by the goal's words buried it under every "Serendipity (film)"
      // (live: a model answered with the word's Wikipedia etymology)
      if (/\b(mean(s|ing)?|definition|define)\b/i.test(goal)) {
        const pos = screen.findIndex((l) => /^\[?(noun|verb|adjective|adverb|mass noun|count noun|n\.|v\.|adj\.)\]?$/i.test(l.trim()));
        const sense = pos >= 0 ? screen.slice(pos + 1, pos + 6).find((l) => !/^\[.*\]$/.test(l.trim()) && (l.match(/[\p{L}]+/gu) ?? []).length >= 4) : undefined;
        if (sense) return { achieved: true, answer: sense.replace(/\s+/g, " ").trim().slice(0, 300), reason: "the dictionary sense after its part of speech", costUsd: 0, ms: Math.round(performance.now() - t0) };
      }
      // "the top story / first result": the line ranked 1, in code (live, a model answered Hacker News' top story with #3)
      if (/\b(top|first|number one|#\s?1)\s+(stor(y|ies)|result|item|post|article|headline|link|song|entry|news)\b/i.test(goal)) {
        // "1. Title" on one line, or "1." alone with the title on the next (Hacker News exposes the rank as its own text)
        const at = screen.findIndex((l) => /^1[.)](\s|$)/.test(l.trim()));
        const ranked = at < 0 ? undefined : screen[at]!.trim().replace(/^1[.)]\s*/, "") || screen[at + 1]?.trim();
        if (ranked && ranked.length >= 2) return { achieved: true, answer: ranked.replace(/\s+/g, " ").slice(0, 300), reason: "the line ranked 1 on screen", costUsd: 0, ms: Math.round(performance.now() - t0) };
      }
      return this.ask(goal, screen.filter((l) => !echo(l)), items, before);
    }
    // a goal that only asks for a STATE ("open the chat with X", "show Y") is achieved if the screen shows it, even
    // when it was already so before the task; everything else must have CHANGED something
    const stateGoal = /\b(open|show|go to|switch to|view|bring up|select)\b/i.test(goal) && !/\b(send|write|type|create|add|make|reply|message|compute|calculate|play|delete|move|save|sort|organi[sz]e)\b/i.test(goal);
    if (stateGoal && fresh.length === 0) return this.ask(goal, screen, items);
    // "search for X" whose results are ALREADY on screen (the app kept an earlier search: live, Podcasts showed the Lex
    // Fridman results from before the task and this rule failed it as "nothing new"): done, if a line other than the
    // search box's own text names the term. Code-only, no classifier call
    const term = goal.match(/\b(?:search(?:es|ed|ing)?\s+(?:for\s+)?|look\s+up\s+|find\s+)["“]?(.+?)["”]?\s*[.?!]?$/i)?.[1]?.trim().toLowerCase();
    if (before && fresh.length === 0 && term && term.length >= 3 && !/\b(and|then|tell|what|which|how)\b/i.test(term)) {
      const boxes = new Set(items.filter((i) => TEXT_INPUT.has(i.role)).map((i) => (i.value ?? i.text).replace(/\s+/g, " ").trim().toLowerCase()));
      const hits = screen.filter((l) => { const s = l.replace(/\s+/g, " ").trim().toLowerCase(); return s.includes(term) && !boxes.has(s) && !s.startsWith("window title:"); });
      if (hits.length) return { achieved: true, answer: hits.slice(0, 3).join(" | ").slice(0, 300), reason: `results for "${term}" are on screen (${hits.length} lines)`, costUsd: 0, ms: Math.round(performance.now() - t0) };
    }
    // an action: something must have CHANGED on screen
    if (before && fresh.length === 0) {
      return { achieved: false, answer: "", reason: "nothing new appeared on screen since the task started", costUsd: 0, ms: Math.round(performance.now() - t0) };
    }
    return this.ask(goal, screen, items, before);
  }

  private async ask(goal: string, screen: string[], items: Item[], before?: string[]) {
    this.stats.asked++;
    return { ...(await this.read(goal, screen, items, before)), llm: true };
  }
}
