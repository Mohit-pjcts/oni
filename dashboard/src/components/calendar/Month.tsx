import type { CSSProperties } from "react";
import type { CalendarEvent } from "@/lib/api";
import { byImportance, courseHue, formatDayLong, monthGrid, parseIso } from "@/lib/calendar";

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], MAX = 3;
export const course = (code: string, codes: string[]) => ({ "--hue": courseHue(code, codes) }) as CSSProperties;

/** The kind of an event as a shape, so nothing depends on colour: a diamond is due, a filled square is an exam. */
export function KindMark({ kind }: { kind: CalendarEvent["kind"] }) {
  return kind === "deadline" || kind === "exam" ? <i className="kind-mark" data-kind={kind} role="img" aria-label={kind} /> : null;
}

export function Month({ month, today, selected, byDay, codes, onSelect }: {
  month: string; today: string; selected: string; byDay: Map<string, CalendarEvent[]>; codes: string[]; onSelect: (iso: string) => void;
}) {
  return (
    <div className="month">
      <div className="month-days" aria-hidden>{WEEKDAYS.map((d) => <span key={d}>{d.slice(0, 3)}</span>)}</div>
      <div className="month-grid" data-testid="calendar-grid">
        {monthGrid(month).map(({ iso, inMonth }) => {
          const events = (byDay.get(iso) ?? []).slice().sort(byImportance), extra = events.length - MAX;
          return (
            <button key={iso} type="button" className="month-day" data-testid={`calendar-day-${iso}`} data-out={!inMonth || undefined} aria-current={iso === today ? "date" : undefined} aria-pressed={iso === selected}
                    aria-label={`${formatDayLong(iso)}, ${events.length ? events.map((e) => `${e.course} ${e.title}`).slice(0, 4).join(", ") : "nothing"}`} onClick={() => onSelect(iso)}>
              <b>{parseIso(iso).getDate()}</b>
              {events.slice(0, MAX).map((e) => (
                <span key={`${e.id}@${iso}`} className="chip" data-testid="calendar-chip" data-kind={e.kind} data-tbc={e.tbc || undefined} style={course(e.course, codes)} title={`${e.course}, ${e.title}`}>
                  <KindMark kind={e.kind} /><span>{e.course === "—" ? e.title : e.course}</span>{e.start_time && e.kind !== "deadline" && <small>{e.start_time}</small>}
                </span>
              ))}
              {extra > 0 && <em>{extra} more</em>}
            </button>
          );
        })}
      </div>
    </div>
  );
}
