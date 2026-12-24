// Stage has no model and no API key of its own: whatever needs thinking, it asks Oni (POST /stage/ask, src/oni/stage_mind.py),
// which answers on Mohit's plans. Stage says what it wants to know, what the answer must look like and whether the quick
// model or the careful one should answer; which models those are is Oni's business.
export type Block = { type: "text"; text: string } | { type: "image"; source: { type: "base64"; media_type: string; data: string } };
export interface Ask {
  system: string;
  user: string | Block[];
  /** JSON schema of the answer */
  answer: Record<string, unknown>;
  /** the better model, which thinks before it answers (pictures, and screens the quick one went round in circles on) */
  careful?: boolean;
  effort?: "low" | "medium" | "high";
  /** asks with the same talk are one conversation; `first` opens it, endTalk() closes it. Any other ask starts from nothing */
  talk?: string;
  first?: boolean;
}
/** costUsd: always 0, a plan bills nothing per question. The run logs have had the field since each call was paid for */
export interface Answer<T> { input: T; model: string; ms: number; costUsd: 0 }
export type Think = <T>(ask: Ask) => Promise<Answer<T>>;

export const oniUrl = () => (process.env.ONI_URL ?? "http://127.0.0.1:8765").replace(/\/+$/, "");

/** no answer. `hopeless`: asking again now cannot help (Oni is off, signed out or at its limit) */
export class NoAnswer extends Error {
  constructor(message: string, readonly hopeless: boolean) { super(hopeless ? `Oni cannot think for Stage: ${message}` : message); }
}

const post = (path: string, ask: Ask, ms: number) =>
  fetch(`${oniUrl()}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(ask), signal: AbortSignal.timeout(ms) });

async function askOni<T>(ask: Ask): Promise<Answer<T>> {
  const t0 = performance.now();
  let res: Response;
  try {
    res = await post("/stage/ask", ask, 250_000);
  } catch (e: any) {
    if (e?.name === "TimeoutError") throw new NoAnswer("Oni did not answer in time", false);
    throw new NoAnswer("Oni is not running", true);
  }
  const said: any = await res.json().catch(() => undefined);
  if (res.status === 404) throw new NoAnswer("this Oni cannot answer Stage yet: restart it", true);
  if (!res.ok || !said?.answer) throw new NoAnswer(String(said?.error ?? `Oni answered ${res.status}`).slice(0, 300), said?.kind === "login" || said?.kind === "rate_limit");
  return { input: said.answer as T, model: String(said.model), ms: Math.round(performance.now() - t0), costUsd: 0 };
}

let thinker: Think = askOni;
/** tests only: a stand-in for Oni (null: the real one) */
export const setThinkerForTests = (t: Think | null) => { thinker = t ?? askOni; };
export const think: Think = (ask) => thinker(ask);

/** a job is about to start: let Oni get a process ready, so that its first question is as quick as the next ones */
export function getReady(ask: Ask): void {
  if (thinker === askOni) void post("/stage/ready", ask, 30_000).catch(() => undefined);
}

export function endTalk(talk: string): void {
  if (thinker === askOni) void fetch(`${oniUrl()}/stage/talks/${encodeURIComponent(talk)}`, { method: "DELETE", signal: AbortSignal.timeout(5000) }).catch(() => undefined);
}
