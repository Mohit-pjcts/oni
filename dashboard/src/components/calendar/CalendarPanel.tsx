// The month, the chosen day, and what is due next. Everything shown is parsed from the Vault's timetable, deadline and tutorial
// notes on each read, so a date corrected there is corrected here. What you add, change or delete here goes into one note of its
// own; the notes it came from are never rewritten.
import { useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Pencil, Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import { Button, IconButton } from "@/components/ui/Button";
import { Confirm } from "@/components/ui/Dialog";
import { Page } from "@/components/ui/Page";
import { Refresh, Shown } from "@/components/ui/State";
import { addCalendarEvent, deleteCalendarEvent, fetchCalendar, updateCalendarEvent, type CalendarData, type CalendarEvent } from "@/lib/api";
import { addMonths, byTime, coversDay, daysBetween, formatDayLong, formatDayShort, formatMonth, formatTimeRange, indexByDay, monthKey, toIso } from "@/lib/calendar";
import { isPhone } from "@/lib/phone";
import { usePanelData } from "@/lib/panel";
import { useRemembered } from "@/lib/remember";
import { diffAgainst, emptyForm, EventFormDialog, formFromEvent, toInput, type EventFormValue } from "./EventFormDialog";
import { course, KindMark, Month } from "./Month";

// Exams and deadlines share a toggle: the question it answers is "what is due", not which of the two it is.
type Group = "class" | "tutorial" | "study" | "due";
const GROUPS: [Group, string][] = [["class", "Classes"], ["tutorial", "Tutorials"], ["study", "Study"], ["due", "Deadlines and exams"]];
const groupOf = (e: CalendarEvent): Group => (e.kind === "exam" || e.kind === "deadline" ? "due" : e.kind);
const ADDED = "Calendar — Added Events";  // the Vault note every change is kept in (calendar_store.ADDED_TITLE)
const KIND: Record<CalendarEvent["kind"], string> = { exam: "Exam", deadline: "Due", class: "Class", tutorial: "Tutorial", study: "Study" };

function relativeDay(from: string, to: string): string {
  const n = daysBetween(from, to);
  return n === 0 ? "Today" : n === 1 ? "Tomorrow" : n === -1 ? "Yesterday" : n > 0 ? `In ${n} days` : `${-n} days ago`;
}

export default function CalendarPanel() {
  const today = toIso(new Date());
  const [month, setMonth] = useState(monthKey(today)), [selected, setSelected] = useState(today);
  const agenda = useRef<HTMLHeadingElement>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [off, setOff] = useRemembered<string[]>("oni-calendar-off", []);  // the kinds and courses switched off
  const [editing, setEditing] = useState<CalendarEvent | "new" | null>(null), [deleting, setDeleting] = useState<CalendarEvent | null>(null);
  const panel = usePanelData<CalendarData>(fetchCalendar), { data } = panel;

  const codes = useMemo(() => (data?.courses ?? []).map((c) => c.code), [data]);
  const hidden = [...GROUPS.map(([id]) => id), ...codes].filter((id) => off.includes(id)).length;
  const visible = useMemo(() => (data?.events ?? []).filter((e) => !off.includes(groupOf(e)) && !off.includes(e.course)), [data, off]);
  const byDay = useMemo(() => indexByDay(visible), [visible]);
  const day = useMemo(() => visible.filter((e) => coversDay(e, selected)).sort(byTime), [visible, selected]);
  const upcoming = useMemo(() => visible.filter((e) => groupOf(e) === "due" && (e.end_date ?? e.date) >= today).slice(0, 6), [visible, today]);

  const goTo = (iso: string) => { setSelected(iso); setMonth(monthKey(iso)); };
  const chooseDay = (iso: string) => {
    setSelected(iso);
    // On short phones reveal just the start of the agenda, keeping the grid within reach.
    if (isPhone()) agenda.current?.scrollIntoView({ block: "nearest" });
  };
  const toggle = (id: string) => setOff(off.includes(id) ? off.filter((x) => x !== id) : [...off, id]);
  const save = async (value: EventFormValue) => {
    if (editing === "new") goTo((await addCalendarEvent(toInput(value))).date);
    else if (editing) { const changes = diffAgainst(formFromEvent(editing), value); if (Object.keys(changes).length) goTo((await updateCalendarEvent(editing.id, changes)).date); }
    void panel.reload();
  };
  const filter = (id: string, label: string, code?: boolean) => (
    <button key={id} type="button" className="filter" aria-pressed={!off.includes(id)} title={code ? data?.courses.find((c) => c.code === id)?.title || id : undefined} onClick={() => toggle(id)}>
      {code && <i className="course-dot" style={course(id, codes)} aria-hidden />}{label}
    </button>
  );

  const due = upcoming.filter((e) => daysBetween(today, e.date) <= 7).length;
  return (
    <Page title="Calendar" line={data && (due ? `${due} ${due === 1 ? "thing is" : "things are"} due in the next 7 days.` : "Nothing is due in the next 7 days.")}
          actions={<><Button kind="solid" onClick={() => setEditing("new")} data-testid="add-event"><Plus aria-hidden />Add event</Button><Refresh panel={panel} /></>}>
      <Shown panel={panel} what="The calendar" rows={5} height="6rem">{(d) => (
        <div className="calendar" data-testid="calendar-panel">
          <div className="calendar-bar">
            <h2 data-testid="calendar-month" aria-live="polite">{formatMonth(month)}</h2>
            <span className="actions"><IconButton label="Previous month" onClick={() => setMonth(addMonths(month, -1))}><ChevronLeft aria-hidden /></IconButton><IconButton label="Next month" onClick={() => setMonth(addMonths(month, 1))}><ChevronRight aria-hidden /></IconButton></span>
            <Button className="calendar-today" onClick={() => goTo(today)}>Today</Button>
            <Button className="calendar-toggle" aria-expanded={filtersOpen} aria-controls="calendar-filters" onClick={() => setFiltersOpen(!filtersOpen)}>
              <SlidersHorizontal aria-hidden />Filters{hidden > 0 && ` · ${hidden} off`}
            </Button>
          </div>
          <div id="calendar-filters" className="filters" data-open={filtersOpen}>
            <div role="group" aria-label="Kinds to show">{GROUPS.map(([id, label]) => filter(id, label))}</div>
            {codes.length > 0 && <div role="group" aria-label="Courses to show">{codes.map((c) => filter(c, c, true))}</div>}
          </div>
          <Month month={month} today={today} selected={selected} byDay={byDay} codes={codes} onSelect={chooseDay} />

          <aside className="calendar-side" aria-label="The chosen day, and what is due">
            <section>
              <h3 ref={agenda} data-testid="agenda-heading" aria-live="polite">{formatDayLong(selected)}</h3><p className="muted">{relativeDay(today, selected)}</p>
              {day.length === 0 ? <p className="agenda-none">Nothing on this day.</p> : (
                <ul className="agenda">{day.map((e) => (
                  <li key={`${e.id}@${selected}`} data-testid="agenda-item" data-kind={e.kind} data-tbc={e.tbc || undefined} style={course(e.course, codes)}>
                    <div>
                      <strong><KindMark kind={e.kind} />{e.title}</strong>
                      <p>{[formatTimeRange(e) ?? (e.tbc ? "Time not known yet" : "All day"), e.location].filter(Boolean).join(", ")}</p>
                      <p className="muted">{[e.course !== "—" && e.course, KIND[e.kind], e.weight, e.end_date && e.date !== selected && `${formatDayShort(e.date)} to ${formatDayShort(e.end_date)}`, e.note].filter(Boolean).join(", ")}</p>
                      {e.detail && <p className="muted">{e.detail}</p>}
                    </div>
                    <span><IconButton label={`Edit ${e.title}`} onClick={() => setEditing(e)}><Pencil aria-hidden /></IconButton><IconButton label={`Delete ${e.title}`} onClick={() => setDeleting(e)}><Trash2 aria-hidden /></IconButton></span>
                  </li>
                ))}</ul>
              )}
            </section>
            {upcoming.length > 0 && (
              <section><h3>Coming up</h3>
                <ul className="upcoming">{upcoming.map((e) => { const start = e.date < today ? today : e.date; return (
                  <li key={e.id}><button type="button" onClick={() => goTo(start)} data-testid="upcoming-item"><KindMark kind={e.kind} /><span>{e.course !== "—" && <b>{e.course}</b>} {e.title}</span><small>{relativeDay(today, start)}</small></button></li>
                ); })}</ul>
              </section>
            )}
            {d.undated.length > 0 && <section><h3>No date yet</h3><ul className="plain-list">{d.undated.map((u) => <li key={u.text}>{u.text}</li>)}</ul></section>}
            {d.warnings.length > 0 && <details className="fold-section text-caution"><summary>{d.warnings.length === 1 ? "1 line in your notes couldn't be read" : `${d.warnings.length} lines in your notes couldn't be read`}</summary><ul className="plain-list">{d.warnings.map((w) => <li key={w}>{w}</li>)}</ul></details>}
            <p className="muted source-line">{d.sources.length ? `Read from ${d.sources.join(", ")}. ` : "No calendar notes were found in the Vault. "}What you change here is kept in “{ADDED}”. The other notes stay as they are.</p>
          </aside>
        </div>
      )}</Shown>

      {editing && (
        <EventFormDialog title={editing === "new" ? "Add event" : "Edit event"} initial={editing === "new" ? emptyForm(selected) : formFromEvent(editing)} courseCodes={codes} onSubmit={save} onClose={() => setEditing(null)}
                         note={editing !== "new" && editing.source !== ADDED ? `This comes from “${editing.source}”, which is left alone. Your change is kept in “${ADDED}”.` : undefined} />
      )}
      {deleting && (
        <Confirm title="Delete this event?" yes="Delete event" onClose={() => setDeleting(null)} onYes={async () => { await deleteCalendarEvent(deleting.id); void panel.reload(); }}>
          “{deleting.title}” on {formatDayShort(deleting.date)} goes from the calendar.{deleting.source !== ADDED && ` It comes from “${deleting.source}”, which is left as it is: the event is only hidden here.`}
        </Confirm>
      )}
    </Page>
  );
}
