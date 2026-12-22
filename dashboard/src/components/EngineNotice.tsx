// Who is answering while Claude can't, why, what waits, and when Claude is back. Nothing at all while Claude answers.
import type { ReactNode } from "react";
import type { Health } from "@/api";

/** "14:05", or "21 Dec, 14:05" when it was not today. */
export function clock(ts: number, now: Date = new Date()): string {
  const at = new Date(ts * 1000);
  const time = at.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return at.toDateString() === now.toDateString() ? time : `${at.toLocaleDateString("en-GB", { day: "numeric", month: "short" })}, ${time}`;
}

const SIGN_IN = <>run <code>claude auth login</code> in Terminal on the Mac.</>;

/** What Oni itself says it is holding back, in one sentence. Conversations are never on this list. */
function waits(h: Health, until: string): string {
  if (h.defer_background) return ` Automations, the brief, the memory pass and the Working Logs wait${until}.`;
  return h.defer_housekeeping ? ` Only the memory pass and the Working Logs wait${until}.` : "";
}

function notice(h: Health): { calm?: boolean; lead: string; rest: ReactNode } | null {
  const { outage, codex } = h, why = h.claude_blocked, back = why === "rate_limit" ? h.usage.resets_at : null;
  if (h.answering === "codex") {
    if (why === "rate_limit") return { calm: true, lead: back ? `Codex is answering until ${clock(back)}.` : "Codex is answering for now.",
      rest: <>{back ? "Claude's usage limit resets then." : "Claude is at its usage limit."}{waits(h, " until then")}</> };
    return { calm: true, lead: "Codex is answering for now.", rest: <>Claude's login has expired{outage && ` (since ${clock(outage.since)})`}.{waits(h, " for Claude")} To bring Claude back, {SIGN_IN}</> };
  }
  if (why) {
    const claude = why === "login" ? `Claude's login has expired${outage ? ` (since ${clock(outage.since)})` : ""}` : `Claude is at its usage limit${back ? ` until ${clock(back)}` : ""}`;
    const fix = why === "login" ? <> To fix it, {SIGN_IN}</> : null;
    if (codex.available) return { lead: "Oni can't answer right now.", rest: <>{claude}, and Codex can't step in{codex.back_at ? ` before ${clock(codex.back_at)}` : ""}.{waits(h, " too")}{fix}</> };
    return { lead: `${claude}.`, rest: <>Oni can't answer until {why === "login" ? "you sign in" : "then"}.{waits(h, " too")}{fix}</> };
  }
  if (outage) return { lead: `Claude can't run right now (since ${clock(outage.since)}).`,
    rest: <>{waits(h, "").trimStart()} Oni checks again at {clock(outage.next_probe_at)}. If it lasts, check the Mac's internet connection and restart Oni.</> };
  return null;
}

export function EngineNotice({ health }: { health: Health }) {
  const said = notice(health);
  if (!said) return null;
  return <div role="status" title={health.outage?.message} data-testid="engine-notice" data-tone={said.calm ? "calm" : undefined} className="notice"><p><strong>{said.lead}</strong> {said.rest}</p></div>;
}
