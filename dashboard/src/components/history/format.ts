// Small display helpers shared by the History panel's components. Pure and
// forgiving on purpose: nearly every input can be null/undefined (a call
// recorded before call tracing existed has no timing, a Stage run logged
// before it recorded its source has none) and the answer is always "show
// nothing" or "show it raw", never a throw.

// How a status chip looks: went wrong, unfinished, or no news. (See .badge in styles/ui.css.)
export const BADGE = { ok: undefined, error: "bad", warn: "care", muted: undefined } as const;

export type Tone = keyof typeof BADGE;

/** 340 -> "340 ms", 1234 -> "1.2 s", 125000 -> "2m 05s". Missing/invalid -> null. */
export function formatDuration(ms: number | null | undefined): string | null {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return null;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const tenths = Math.round(ms / 100) / 10;
  if (tenths < 60) return `${tenths.toFixed(1)} s`;
  const total = Math.round(ms / 1000);
  return `${Math.floor(total / 60)}m ${String(total % 60).padStart(2, "0")}s`;
}

/** Stage reports task/run time in (fractional) seconds. */
export function formatSeconds(seconds: number | null | undefined): string | null {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return null;
  return formatDuration(seconds * 1000);
}

// Up to 5 decimals, not the cost panel's 4: a single Stage helper call
// costs fractions of a cent ($0.00031), and rounding that to $0.0003 would
// hide exactly the figure someone opens this panel to look at.
const usdFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 5,
});

export function formatUsd(value: number | null | undefined): string | null {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  return usdFormatter.format(value);
}

/** 12345 -> "12,345" (fixed locale so a count reads the same everywhere). */
export function formatCount(value: number): string {
  return value.toLocaleString("en-US");
}

/** Local date + time for an ISO string; anything unparseable is returned as is. */
export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

/** Local clock time (HH:MM:SS) — for a line inside an already-dated run. */
export function formatClock(iso: string | null | undefined): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}
