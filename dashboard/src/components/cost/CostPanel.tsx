// What is left of each allowance Oni spends from (src/oni/limits.py). Oni runs on subscriptions, so these are shares used and
// balances, not estimates in dollars. Each card stands alone: one that can't be read says why and never blanks the others.
import { useState, type ReactNode } from "react";
import { CircleAlert } from "lucide-react";
import { Confirm } from "@/components/ui/Dialog";
import { Switch } from "@/components/ui/Field";
import { Page } from "@/components/ui/Page";
import { Refresh, Shown } from "@/components/ui/State";
import { fetchLimits, switchCap, type Caps, type Limits, type LimitWindow } from "@/lib/api";
import { formatMonth } from "@/lib/calendar";
import { usePanelData } from "@/lib/panel";
import { WhatUsedIt } from "./WhatUsedIt";

/** "in 2h 14m" / "in 3d 4h" for a unix-seconds reset time. */
const capital = (s: string) => s[0].toUpperCase() + s.slice(1);

export function resetsIn(ts: number | null | undefined, now = Date.now() / 1000): string | null {
  if (!ts) return null;
  const s = Math.max(0, Math.round(ts - now));
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (s === 0) return "now";
  return d > 0 ? `in ${d}d ${h}h` : h > 0 ? `in ${h}h ${m}m` : `in ${Math.max(1, m)}m`;
}

/** "3 min ago" for a unix-seconds time. */
export function ago(ts: number | null | undefined, now = Date.now() / 1000): string | null {
  if (!ts) return null;
  const s = Math.max(0, now - ts);
  if (s < 90) return "just now";
  if (s < 5400) return `${Math.round(s / 60)} min ago`;
  if (s < 172800) return `${Math.round(s / 3600)} hours ago`;
  return `${Math.round(s / 86400)} days ago`;
}

/** Dollars; a balance that rounds to zero (RunPod's is a fraction of a cent below it) reads $0.00, never "$-0.00". */
export const usd = (n: number | undefined) => {
  if (n === undefined) return "—";
  const r = Math.round(n * 100) / 100;
  return r === 0 ? "$0.00" : `${r < 0 ? "-" : ""}$${Math.abs(r).toFixed(2)}`;
};

/** A share used. The words carry the state; the colour of the bar only repeats them. */
function Meter({ label, used, resets, detail }: { label: string; used: number | null | undefined; resets?: number | null; detail?: string }) {
  const known = used != null, pct = known ? Math.round(Math.min(1, Math.max(0, used)) * 100) : 0, when = resetsIn(resets);
  const level = pct >= 90 ? "high" : pct >= 70 ? "care" : undefined, state = pct >= 100 ? "used up" : level === "high" ? "nearly used up" : level === "care" ? "getting full" : null;
  return (
    <div className="meter" data-testid={`bar-${label}`}>
      <p><span>{label}</span><b>{known ? `${pct}% used` : "Not known yet"}</b></p>
      <div className="meter-track" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? pct : undefined} aria-valuetext={known ? `${pct}% used${state ? `, ${state}` : ""}` : "not known yet"}><i data-level={level} style={{ width: `${pct}%` }} /></div>
      {(when || detail || state) && <small>{capital([state, detail, when && `resets ${when}`].filter(Boolean).join(", "))}</small>}
    </div>
  );
}

function Card({ title, sub, error, note, children }: { title: string; sub?: string | null; error?: string; note?: string | null; children: ReactNode }) {
  return (
    <section className="card cost-card" aria-label={title}>
      <h2>{title}{sub && <span className="badge">{sub}</span>}</h2>
      {error ? <p className="ended" data-tone="bad"><CircleAlert aria-hidden /><span><strong>Can't be read right now.</strong> {error}</span></p> : children}
      {!error && note && <p className="muted">{note}</p>}
    </section>
  );
}

const windowLabel = (w: LimitWindow | null | undefined, fallback: string) =>
  !w?.window_minutes ? fallback : w.window_minutes >= 1440 ? `${Math.round(w.window_minutes / 1440)}-day window` : `${Math.round(w.window_minutes / 60)}-hour window`;
const claudeStatus = (s: string | undefined) => (s === "rejected" ? "Limit reached" : s === "allowed_warning" ? "Close to the limit" : null);

/** One of Oni's own limits. The label says what it does while it is on, so the switch reads the same in both states. */
function Cap({ name, label, caps, onSwitch }: { name: keyof Caps; label: string; caps: Caps; onSwitch: (name: keyof Caps, on: boolean) => void }) {
  return <Switch label={label} checked={caps[name]} onChange={(e) => onSwitch(name, e.target.checked)} />;
}

export default function CostPanel() {
  const [asking, setAsking] = useState(false), [failed, setFailed] = useState<string | null>(null);
  const panel = usePanelData<Limits>(() => fetchLimits(), { every: 60_000 });
  const fresh = () => void fetchLimits(true).then((d) => panel.set(() => d), () => panel.reload());
  const put = async (name: keyof Caps, on: boolean) => {
    const caps = await switchCap(name, on);
    panel.set((d) => ({ ...d, caps }));
    setFailed(null);
  };
  // Only RunPod's cap stands between a mistake and a bill, so only that one asks.
  const onSwitch = (name: keyof Caps, on: boolean) => (name === "runpod" && !on ? setAsking(true) : void put(name, on).catch((e: Error) => setFailed(e.message)));
  return (
    <Page title="Cost" line="How much is left of what Oni runs on." actions={<Refresh panel={panel} onRefresh={fresh} />}>
      <Shown panel={panel} what="The balances" rows={2} height="14rem">{({ claude: c, codex: x, elevenlabs: e, runpod: r, caps, read_at }) => (
        <div data-testid="cost-panel">
          <div className="cost-grid">
            <Card title="Claude" sub={claudeStatus(c.status)} error={c.error} note={c.seen_at ? `A subscription. As of Oni's last turn, ${ago(c.seen_at)}.${c.resets_at ? ` The window that limits it resets ${resetsIn(c.resets_at)}.` : ""}` : "Known after Oni's first turn since it started."}>
              <Meter label="5-hour window" used={c.five_hour} />
              <Meter label="7-day window" used={c.seven_day} />
              <Cap name="claude_five_hour" label="Pause background jobs above 70% of the 5 hours" caps={caps} onSwitch={onSwitch} />
              <Cap name="claude_week" label="Pause background jobs above 90% of the week" caps={caps} onSwitch={onSwitch} />
            </Card>
            <Card title="Codex" sub={x.plan && capital(x.plan)} error={x.error} note={x.seen_at ? `A subscription, used when Claude can't run. As of its last session, ${ago(x.seen_at)}.${x.credits ? ` Credits: ${x.credits}.` : ""}` : "A subscription, used when Claude can't run."}>
              <Meter label={windowLabel(x.five_hour, "5-hour window")} used={x.five_hour?.used} resets={x.five_hour?.resets_at} />
              <Meter label={windowLabel(x.weekly, "7-day window")} used={x.weekly?.used} resets={x.weekly?.resets_at} />
              <Cap name="codex" label="Keep the last of Codex for conversations" caps={caps} onSwitch={onSwitch} />
            </Card>
            <Card title="ElevenLabs" sub={e.tier && capital(e.tier)} error={e.error} note={caps.elevenlabs && e.floor && e.floor > 1 ? `Talk doesn't start with fewer than ${e.floor.toLocaleString("en-GB")} credits left.` : null}>
              <Meter label="Voice credits this month" used={e.limit ? (e.used ?? 0) / e.limit : null} resets={e.resets_at} detail={e.left !== undefined && e.limit ? `${e.left.toLocaleString("en-GB")} of ${e.limit.toLocaleString("en-GB")} left` : undefined} />
              <Cap name="elevenlabs" label="Keep credits back for spoken replies" caps={caps} onSwitch={onSwitch} />
            </Card>
            <Card title="RunPod" sub={r.month && formatMonth(r.month)} error={r.error} note={r.account_error ?? (r.spend_per_hour ? `Spending ${usd(r.spend_per_hour)} an hour right now.` : "Nothing is running.")}>
              {caps.runpod ? <Meter label="Oni's monthly cap" used={r.cap ? (r.spent ?? 0) / r.cap : null} detail={`${usd(r.spent)} of ${usd(r.cap)} spent`} />
                : <p className="cost-fact"><span>Spent this month, with no cap</span><b>{usd(r.spent)}</b></p>}
              <Cap name="runpod" label={`Stop at ${usd(r.cap)} a month`} caps={caps} onSwitch={onSwitch} />
              <p className="cost-fact"><span>Account balance</span><b data-testid="runpod-balance">{usd(r.balance)}</b></p>
            </Card>
          </div>
          <p className="muted source-line">Read {ago(read_at)}. This page reads them again every minute.</p>
        </div>
      )}</Shown>
      {failed && <p className="ended" data-tone="bad" role="alert"><CircleAlert aria-hidden /><span><strong>The limit was not changed.</strong> {failed}</span></p>}
      {asking && <Confirm title="Switch the RunPod cap off?" yes="Switch it off" onClose={() => setAsking(false)} onYes={() => put("runpod", false)}>RunPod costs real money. Without the cap, only your RunPod balance stops Oni from spending.</Confirm>}
      <WhatUsedIt />
    </Page>
  );
}
