import type { Health } from "@/api";

const pct = (n: number) => `${Math.round(n * 100)}%`;

function Meter({ used, label, minor }: { used: number; label: string; minor: boolean }) {
  return (
    <span className="usage-meter" data-hot={used >= 0.7 || undefined} data-minor={minor || undefined}>
      <span>{label}</span><b>{pct(used)}</b>
      <i aria-hidden><i style={{ width: pct(Math.max(0, Math.min(1, used))) }} /></i>
    </span>
  );
}

/** How much of the Claude subscription is used. In a narrower window only the window that is fuller stays. */
export function Usage({ health, onOpen }: { health: Health | null; onOpen: () => void }) {
  const u = health?.usage;
  if (!u || u.five_hour == null) return null;
  const week = u.seven_day, weekFuller = week != null && week > u.five_hour;
  return (
    <button type="button" className="usage" onClick={onOpen} title={health.defer_background ? "Automations and the brief wait until there is more room. Open Cost" : "How much of your Claude subscription is used. Open Cost"}>
      <Meter used={u.five_hour} label="5 hours" minor={weekFuller} />
      {week != null && <Meter used={week} label="Week" minor={!weekFuller} />}
    </button>
  );
}
