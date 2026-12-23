// What the user says while holding the talk key, as text: ElevenLabs Scribe v3 Live. The overlay sends the sound here (16 kHz, 16
// bit, mono) from the moment the keys go down; the key never leaves this process. The Mac's own recognition runs beside it in the
// overlay and takes over when this one cannot be used: offline, no key, credits nearly gone, or STAGE_EARS=mac.
// Measured on 12 recordings of spoken orders: all right, first words after 0.6 s, final text 0.3 s after the end, 320 credits an hour.

const API = "api.elevenlabs.io/v1";
const MODEL = "scribe_v3_live";
const KEEP_CREDITS = 300; // never into paid overage
const OPEN_MS = 3000; // no session by then: the Mac's words are used
const LAST_MS = 1500; // how long the final text may take after the keys were let go

/** `key` needs ElevenLabs' "Speech to Text" permission: a key made only for speaking is refused with auth_error */
export interface EarsOptions { key?: string; terms?: string[]; url?: string; onText: (text: string) => void; onSound?: (loud: boolean) => void; onFail?: () => void }

let offUntil = 0; // a bad key, an empty quota: not tried again for a while
let left: { credits: number; at: number } | undefined;
async function checkCredits(key: string) {
  if (left && Date.now() - left.at < 10 * 60_000) return;
  left = { credits: left?.credits ?? Infinity, at: Date.now() };
  try {
    const j: any = await (await fetch(`https://${API}/user/subscription`, { headers: { "xi-api-key": key }, signal: AbortSignal.timeout(4000) })).json();
    if (Number.isFinite(j.character_limit - j.character_count)) left.credits = j.character_limit - j.character_count;
  } catch { /* unknown: the API refuses by itself when nothing is left */ }
}

/** can ElevenLabs be used for the next thing said? */
export const earsReady = (key = process.env.ELEVENLABS_API_KEY?.trim()) =>
  !!key && process.env.STAGE_EARS !== "mac" && Date.now() >= offUntil && (left?.credits ?? Infinity) > KEEP_CREDITS;

/** names it should expect: sites, and the apps on this Mac (at most 100 names and 1000 characters are accepted) */
export function keyterms(apps: string[]): string[] {
  const out: string[] = [];
  let size = 0;
  for (const t of new Set(["GitHub", "YouTube", "Instagram", "Wikipedia", "Gmail", "WhatsApp", "Hacker News", "Oni", ...apps])) {
    const clean = t.replace(/[^\p{L}\p{N} .&'-]/gu, "").trim();
    if (clean.length < 3 || clean.length > 30 || out.length >= 90 || size + clean.length > 900) continue;
    out.push(clean); size += clean.length;
  }
  return out;
}

/** how loud a piece of sound is, 0 to 1 */
export function loudness(pcm: Uint8Array): number {
  const v = new DataView(pcm.buffer, pcm.byteOffset, pcm.byteLength), n = pcm.byteLength >> 1;
  let sum = 0;
  for (let i = 0; i < n; i++) { const x = v.getInt16(i * 2, true) / 32768; sum += x * x; }
  return n ? Math.sqrt(sum / n) : 0;
}

/** one hold of the talk key */
export class Ears {
  private ws?: WebSocket;
  private waiting: string[] = []; // sound from before the line was open
  private open = false;
  private done: string[] = []; // finished parts (it ends one by itself after about 36 s)
  private part = "";
  private floor = 0.01; // how loud the room is
  private last?: () => void;
  failed = false;

  constructor(private readonly o: EarsOptions) {
    const key = o.key ?? process.env.ELEVENLABS_API_KEY?.trim() ?? "";
    if (!o.url) void checkCredits(key);
    const u = new URL(o.url ?? `wss://${API}/speech-to-text/realtime`);
    for (const [k, v] of Object.entries({ model_id: MODEL, audio_format: "pcm_16000", language_code: "en", commit_strategy: "manual" })) u.searchParams.set(k, v);
    for (const t of o.terms ?? []) u.searchParams.append("keyterms", t);
    try {
      this.ws = new WebSocket(u.toString(), { headers: { "xi-api-key": key } } as any);
    } catch { this.fail("no connection"); return; }
    const late = setTimeout(() => { if (!this.open) this.fail("no answer"); }, OPEN_MS);
    this.ws.onerror = () => this.fail("no connection");
    this.ws.onclose = () => { clearTimeout(late); if (this.last || !this.open) this.fail("closed"); };
    this.ws.onmessage = (e) => this.message(String(e.data));
  }

  private message(raw: string) {
    let m: any;
    try { m = JSON.parse(raw); } catch { return; }
    if (m.message_type === "session_started") {
      this.open = true;
      for (const x of this.waiting.splice(0)) this.ws!.send(x);
    } else if (m.message_type === "partial_transcript") { this.part = String(m.text ?? ""); this.o.onText(this.text); }
    else if (m.message_type === "committed_transcript") {
      this.done.push(String(m.text ?? "")); this.part = "";
      this.o.onText(this.text);
      this.last?.();
    } else if (m.error) {
      if (/^(auth_error|quota_exceeded)$/.test(m.message_type)) offUntil = Date.now() + (m.message_type === "auth_error" ? 60_000 : 30 * 60_000); // a key can be given the permission at any time
      // too short a hold to hold a word is not a fault of the line
      if (m.message_type === "insufficient_audio_activity" || m.message_type === "commit_throttled") this.last?.();
      else this.fail(`${m.message_type}: ${m.error}`);
    }
  }

  private fail(why: string) {
    if (this.failed) return;
    this.failed = true;
    console.log(`[ears] ${why.slice(0, 160)}: using the Mac's own recognition`);
    this.o.onFail?.();
    this.last?.();
    try { this.ws?.close(); } catch { /* it is closed */ }
  }

  /** everything heard so far */
  get text() { return [...this.done, this.part].filter((x) => x.trim()).join(" ").replace(/\s+/g, " ").trim(); }

  private post(pcm: Uint8Array | undefined, commit: boolean) {
    const m = JSON.stringify({ message_type: "input_audio_chunk", audio_base_64: pcm ? Buffer.from(pcm).toString("base64") : "", commit, sample_rate: 16000 });
    if (this.open) this.ws!.send(m); else this.waiting.push(m);
  }

  hear(pcm: Uint8Array) {
    if (this.failed) return;
    const loud = loudness(pcm);
    this.floor = loud < this.floor ? this.floor * 0.7 + loud * 0.3 : Math.min(0.02, this.floor * 1.01);
    this.o.onSound?.(loud > Math.max(0.008, this.floor * 3));
    this.post(pcm, false);
  }

  /** the keys were let go: the whole text, or undefined if the Mac's own words have to do */
  async finish(): Promise<string | undefined> {
    if (this.failed) return undefined;
    await new Promise<void>((resolve) => {
      const t = setTimeout(() => this.last?.(), LAST_MS + (this.open ? 0 : OPEN_MS / 2));
      this.last = () => { clearTimeout(t); this.last = undefined; resolve(); };
      this.post(undefined, true);
    });
    this.drop();
    return this.text || undefined;
  }

  drop() { this.last = undefined; this.open = true; this.failed = true; try { this.ws?.close(); } catch { /* it is closed */ } }
}
