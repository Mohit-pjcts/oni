import type { Health } from "../api";

const pct = (n: number | null) => (n == null ? "–" : `${Math.round(n * 100)}%`);

export function Usage({ health }: { health: Health | null }) {
  if (!health) return <div className="usage offline">Backend offline</div>;
  const u = health.usage;
  const hot = (u.five_hour ?? 0) >= 0.7;
  return (
    <div className={`usage ${hot ? "hot" : ""}`} title={hot ? "Background jobs are paused above 70% of the 5-hour window" : "Claude subscription usage"}>
      <span className="chip">{health.engine}</span> 5h {pct(u.five_hour)} · 7d {pct(u.seven_day)}
    </div>
  );
}
