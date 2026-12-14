import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { InstrumentCard } from "@/components/ui/instrument-card";
import { fetchLimits, type LimitWindow, type Limits } from "@/lib/api";
import { cn } from "@/lib/utils";

// The Cost tab: what is left of each allowance Oni spends from (src/oni/limits.py). Oni runs on subscriptions, so
// these are usage fractions and balances, not dollar estimates. Each card stands alone: a provider that can't be read
// says why on its own card and never blanks the others.

const REFRESH_MS = 60_000;

/** "in 2h 14m" / "in 3d 4h" for a unix-seconds reset time. */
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
  if (s < 172800) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} days ago`;
}

/** Dollars; a balance that rounds to zero (RunPod's is a fraction of a cent below it) reads $0.00, never "$-0.00". */
export const usd = (n: number | undefined) => {
  if (n === undefined) return "—";
  const r = Math.round(n * 100) / 100;
  return r === 0 ? "$0.00" : `${r < 0 ? "-" : ""}$${Math.abs(r).toFixed(2)}`;
};

function Bar({ label, used, resets, detail }: { label: string; used: number | null | undefined; resets?: number | null; detail?: string }) {
  const known = used !== null && used !== undefined;
  const pct = known ? Math.min(100, Math.max(0, used * 100)) : 0;
  const tone = !known ? "bg-graphite/40" : pct >= 90 ? "bg-rust" : pct >= 70 ? "bg-amber-400" : "bg-operator";
  const when = resetsIn(resets);
  return (
    <div className="flex flex-col gap-1" data-testid={`bar-${label}`}>
      <div className="flex items-baseline justify-between gap-2 text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span className="font-mono tabular-nums text-foreground">{known ? `${Math.round(pct)}% used` : "—"}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-graphite/25" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? Math.round(pct) : undefined}>
        <div className={cn("h-full rounded-full transition-[width] duration-700", tone)} style={{ width: `${pct}%` }} />
      </div>
      {(when || detail) && <div className="font-mono text-[0.68rem] text-muted-foreground">{[detail, when && `resets ${when}`].filter(Boolean).join(" · ")}</div>}
    </div>
  );
}

function Card({ title, sub, error, note, index, children }: {
  title: string; sub?: string | null; error?: string; note?: string | null; index: number; children?: React.ReactNode;
}) {
  return (
    <InstrumentCard className="flex flex-col gap-3 p-4" reveal revealDelayMs={index * 90}>
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-medium text-foreground">{title}</h2>
        {sub && <span className="font-mono text-[0.68rem] text-muted-foreground">{sub}</span>}
      </div>
      {error ? <p className="text-xs text-muted-foreground">{error}</p> : children}
      {note && <p className="text-[0.68rem] text-muted-foreground">{note}</p>}
    </InstrumentCard>
  );
}

const windowLabel = (w: LimitWindow | null | undefined, fallback: string) =>
  !w?.window_minutes ? fallback : w.window_minutes >= 1440 ? `${Math.round(w.window_minutes / 1440)}-day window` : `${Math.round(w.window_minutes / 60)}-hour window`;

export function CostPanel() {
  const [data, setData] = useState<Limits | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback((fresh = false) => {
    setLoading(true);
    fetchLimits(fresh)
      .then((d) => { setData(d); setError(null); })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => { load(); const id = setInterval(() => load(), REFRESH_MS); return () => clearInterval(id); }, [load]);

  const c = data?.claude, x = data?.codex, e = data?.elevenlabs, r = data?.runpod;
  return (
    <div className="flex h-full flex-col gap-3 overflow-y-auto" data-testid="cost-panel">
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">How much of each allowance is left. Claude and Codex are subscriptions (usage windows, no per-turn charge); ElevenLabs and RunPod are credit balances.</p>
        <Button variant="outline" size="sm" onClick={() => load(true)} disabled={loading}>{loading ? "Refreshing…" : "Refresh"}</Button>
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {data && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Card title="Claude" sub={c?.status === "rejected" ? "limit reached" : c?.status && c.status !== "unknown" ? c.status.replace("_", " ") : null} error={c?.error} index={0}
                note={c?.seen_at ? `As of the last turn, ${ago(c.seen_at)}.` : "Shown after Oni's first turn since the backend started."}>
            <Bar label="5-hour window" used={c?.five_hour} resets={c?.status === "rejected" ? c?.resets_at : null} />
            <Bar label="7-day window" used={c?.seven_day} />
          </Card>
          <Card title="Codex" sub={x?.plan ?? null} error={x?.error} index={1}
                note={x?.seen_at ? `From Codex's last session, ${ago(x.seen_at)}.${x.credits ? ` Credits: ${x.credits}.` : ""}` : null}>
            <Bar label={windowLabel(x?.five_hour, "5-hour window")} used={x?.five_hour?.used} resets={x?.five_hour?.resets_at} />
            <Bar label={windowLabel(x?.weekly, "weekly window")} used={x?.weekly?.used} resets={x?.weekly?.resets_at} />
          </Card>
          <Card title="ElevenLabs" sub={e?.tier ?? null} error={e?.error} index={2}
                note={e?.floor ? `Talk refuses to start below ${e.floor.toLocaleString()} credits left.` : null}>
            <Bar label="Monthly credits" used={e?.limit ? (e.used ?? 0) / e.limit : null} resets={e?.resets_at}
                 detail={e?.left !== undefined && e.limit ? `${e.left.toLocaleString()} of ${e.limit.toLocaleString()} left` : undefined} />
          </Card>
          <Card title="RunPod" sub={r?.month ?? null} error={r?.error} index={3}
                note={r?.account_error ?? (r?.spend_per_hour ? `Spending ${usd(r.spend_per_hour)}/h right now.` : "Nothing running.")}>
            <Bar label="Oni's monthly cap" used={r?.cap ? (r.spent ?? 0) / r.cap : null} detail={`${usd(r?.spent)} of ${usd(r?.cap)} spent`} />
            <div className="flex items-baseline justify-between text-xs">
              <span className="text-muted-foreground">Account balance</span>
              <span className="font-mono tabular-nums text-foreground" data-testid="runpod-balance">{usd(r?.balance)}</span>
            </div>
          </Card>
        </div>
      )}
      {data?.read_at && <p className="text-[0.68rem] text-muted-foreground">Balances read {ago(data.read_at)}; refreshes every minute.</p>}
    </div>
  );
}
