import type { Outage } from "../api";

/** "14:05", or "21 Dec, 14:05" when it was not today. */
export function clock(ts: number, now: Date = new Date()): string {
  const at = new Date(ts * 1000);
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return at.toDateString() === now.toDateString() ? time : `${at.toLocaleDateString("en-GB", { day: "numeric", month: "short" })}, ${time}`;
}

/** One calm line while Claude cannot run: what is wrong, since when, what is paused, and how to fix it. */
export function OutageBanner({ outage }: { outage: Outage }) {
  const login = outage.kind === "login";
  return (
    <div role="status" title={outage.message} data-testid="outage"
         className="absolute inset-x-0 top-0 z-30 border-b border-border bg-card/95 px-3 py-1 text-center text-xs text-foreground">
      <strong className="font-medium">{login ? "Claude's login has expired" : "Claude can't run right now"}</strong>
      {` (since ${clock(outage.since)}). Background jobs are paused. `}
      {login
        ? <>To fix it, run <code>claude auth login</code> in Terminal on the Mac.</>
        : `Oni checks again at ${clock(outage.next_probe_at)}. If it lasts, check the Mac's internet connection and restart Oni.`}
    </div>
  );
}
