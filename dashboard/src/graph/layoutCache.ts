// Layout positions cached in localStorage by graph version, so reopening the app draws instantly with no simulation.
import { runLayout, type LayoutInput } from "./layout";

interface Cached { version: string; ids: string[]; xy: number[] }

const key = (name: string) => `oni-layout-${name}`;

function read(name: string): Cached | null {
  try { return JSON.parse(localStorage.getItem(key(name)) ?? "null"); } catch { return null; }
}

function layoutInWorker(input: LayoutInput): Promise<Float32Array> {
  if (typeof Worker === "undefined") return Promise.resolve(runLayout(input));
  return new Promise((resolve) => {
    const w = new Worker(new URL("./layoutWorker.ts", import.meta.url), { type: "module" });
    w.onmessage = (e: MessageEvent<Float32Array>) => { resolve(e.data); w.terminate(); };
    w.onerror = () => { w.terminate(); resolve(runLayout(input)); };  // no worker support: lay out on this thread, once
    w.postMessage(input);
  });
}

/** Positions for `ids`: from the cache if the version matches, else computed (seeded from the last cache) and stored. */
export async function layoutFor(name: string, version: string, ids: string[], links: [number, number][], radius: ArrayLike<number>,
                                opts: Pick<LayoutInput, "linkDistance" | "charge" | "aspect"> = {}): Promise<Float32Array> {
  const cached = read(name);
  if (cached && cached.version === version && cached.ids.length === ids.length) return Float32Array.from(cached.xy);
  const old = new Map<string, [number, number]>();
  cached?.ids.forEach((id, i) => old.set(id, [cached.xy[2 * i], cached.xy[2 * i + 1]]));
  const seed = old.size ? Float32Array.from({ length: 2 * ids.length }, (_, k) => old.get(ids[k >> 1])?.[k & 1] ?? NaN) : null;
  const xy = await layoutInWorker({ n: ids.length, links, seed, radius, ...opts });
  try { localStorage.setItem(key(name), JSON.stringify({ version, ids, xy: Array.from(xy, (v) => Math.round(v * 10) / 10) } satisfies Cached)); } catch { /* storage full: next open just recomputes */ }
  return xy;
}
