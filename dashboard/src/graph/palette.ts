// Colours for the two graphs. Both sit on a dark glass panel in either theme, so one palette serves both.
export const READ = 0xb9a6ff;     // a note Oni opened: the app's violet accent
export const SEARCH = 0x7cc4ff;   // a note a search surfaced
export const WRITE = 0xf0b64a;    // a note Oni wrote
export const FAIL = 0xff6b78;
export const AMBER = 0xf0b64a;
export const SUPERVISOR = 0xb9a6ff;
export const SUBAGENT = 0x62e0c6;

function hsl(h: number, s: number, l: number): number {
  const k = (n: number) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
  const f = (n: number) => l - a * Math.max(-1, Math.min(k(n) - 3, Math.min(9 - k(n), 1)));
  return (Math.round(f(0) * 255) << 16) | (Math.round(f(8) * 255) << 8) | Math.round(f(4) * 255);
}

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); }
  return h >>> 0;
}

/** A muted, stable colour per folder / toolbox: tinted grey, so the graph reads as one calm field with hints of grouping. */
export const groupColor = (name: string, lightness = 0.66, saturation = 0.28) => hsl(hash(name) % 360, saturation, lightness);
