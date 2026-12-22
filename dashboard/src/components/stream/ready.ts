// While you write, Oni gets a session ready for the message, so that sending it does not have to wait for that.
import { streamApi } from "@/lib/stream";

const EVERY_MS = 1000, LASTS_MS = 4 * 60_000;  // a ready session is kept for ten minutes, so asking again within a few is wasted
const DRAFT_MAX = 2000;

let asked = { what: "", at: -LASTS_MS }, waiting: ReturnType<typeof setTimeout> | undefined;

/** `draft` is what is in the box when no Space was chosen for it: its words say better than `space` where it will go. */
export function getReady(space: string, draft: string | null) {
  clearTimeout(waiting);
  const words = draft?.slice(0, DRAFT_MAX) ?? "", what = `${space}\n${words}`;
  if (what === asked.what && performance.now() - asked.at < LASTS_MS) return;
  const ask = () => {
    const mine = asked = { what, at: performance.now() };
    // It only makes the first words come sooner, so a failure is nobody's concern; the next letter tries again.
    void streamApi.warm(space, words).catch(() => { if (asked === mine) asked = { ...mine, what: "" }; });
  };
  const wait = asked.at + EVERY_MS - performance.now();
  if (wait > 0) waiting = setTimeout(ask, wait); else ask();
}

/** The message is on its way: what was still to be asked about it no longer matters, and the next one starts afresh. */
export function sent() {
  clearTimeout(waiting);
  asked = { what: "", at: asked.at };
}
