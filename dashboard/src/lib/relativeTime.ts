/** "3 days ago" for an ISO time or unix seconds; an unreadable one is shown as it came. */
export function relativeTime(when: string | number, now = Date.now()): string {
  const then = typeof when === "number" ? when * 1000 : new Date(when).getTime();
  if (Number.isNaN(then)) return String(when);
  const minutes = Math.max(0, Math.round((now - then) / 60_000)), hours = Math.round(minutes / 60), days = Math.round(hours / 24), months = Math.round(days / 30);
  const say = (n: number, unit: string) => `${n} ${unit}${n === 1 ? "" : "s"} ago`;
  if (minutes < 2) return "just now";
  if (minutes < 60) return say(minutes, "minute");
  if (hours < 24) return say(hours, "hour");
  if (days < 30) return say(days, "day");
  return months < 12 ? say(months, "month") : say(Math.round(months / 12), "year");
}

/** "Today, 08:00", "Tuesday, 08:00", "3 March, 08:00": when something happened or will, in this Mac's own time. */
export function dayTime(when: string | number, now = new Date()): string {
  const d = new Date(typeof when === "number" ? when * 1000 : when);
  if (Number.isNaN(d.getTime())) return String(when);
  const days = Math.round((new Date(now.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86_400_000);
  const day = days === 0 ? "Today" : days === 1 ? "Yesterday" : days === -1 ? "Tomorrow" : Math.abs(days) < 7 ? d.toLocaleDateString("en-GB", { weekday: "long" }) : d.toLocaleDateString("en-GB", { day: "numeric", month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
  return `${day}, ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}
