// Hands-free: "Oni" wakes Stage, "sleep" puts it back to sleep. The overlay listens for the name on this Mac alone; what sounds
// like it is written out by ElevenLabs, and that text decides here. Measured on 26 recordings: the Mac writes "Oni" as "only",
// "honey" or "funny" more often than not, so its word is only a first filter; ElevenLabs' finished text was right every time.
import { startsLive } from "./live.ts";

const NAME = /^\W*(?:(?:hey|ok|okay|hi)\W+)?(?:oni|onie|onee|ony|oney|ohni|o'ni|oh ni)\b[\s,.!?:;-]*/i;
const SOUNDS_LIKE = /^\W*(?:(?:hey|ok|okay|hi|pay)\W+)?(?:only|honey|funny|annie|tony|pony|phony|bony|owny)\b[\s,.!?:;-]*/i;
const SLEEP = "(?:(?:okay|ok|now|please|you can|oni)\\W+)*(?:go (?:back )?to )?sleep(?:\\W+(?:now|please|oni))*\\W*$";
const ONLY_SLEEP = new RegExp(`^\\W*${SLEEP}`, "i");
const THEN_SLEEP = new RegExp(`[.,!?;]\\s*(?:and |then )*${SLEEP}`, "i");

/** what follows the name. undefined: Oni was not called. `mac`: the words are the Mac's own, which cannot spell the name */
export function afterName(text: string, mac = false): string | undefined {
  const m = text.match(NAME);
  if (m) return text.slice(m[0].length);
  const like = mac ? text.match(SOUNDS_LIKE) : null;
  if (!like) return undefined;
  const rest = text.slice(like[0].length);
  return !rest.trim() || startsLive(rest) ? rest : undefined; // "only one of them is open" is not a call
}

/** "sleep", or an order with "sleep" after it: what is left to do, and whether to sleep then */
export function thenSleep(text: string): { text: string; sleep: boolean } {
  if (ONLY_SLEEP.test(text)) return { text: "", sleep: true };
  const m = text.match(THEN_SLEEP);
  return m ? { text: text.slice(0, m.index).trim(), sleep: true } : { text, sleep: false };
}
