import type { Health } from "@/api";

const pct = (n: number) => `${Math.round(n * 100)}%`;

/** How much of the Claude subscription is used. In a narrower window only the window that is fuller stays. */
export function Usage({ health, onOpen }: { health: Health | null; onOpen: () => void }) {
  const u = health?.usage;
  if (!u || u.five_hour == null) return null;
  const hot = u.five_hour >= 0.7, week = u.seven_day, weekFuller = week != null && week > u.five_hour;
  return (
    <button type="button" className="usage" data-hot={hot || undefined} onClick={onOpen} title={health.defer_background ? "Automations and the brief wait until there is more room. Open Cost" : "How much of your Claude subscription is used. Open Cost"}>
      <span data-minor={weekFuller || undefined}><b>{pct(u.five_hour)}</b> of 5 hours</span>
      {week != null && <span data-minor={!weekFuller || undefined}><b>{pct(week)}</b> of the week</span>}
    </button>
  );
}
