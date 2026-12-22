import { useId, useState, type InputHTMLAttributes } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { plainError } from "@/components/ui/State";
import type { CalendarEvent, CalendarEventInput, CalendarEventKind } from "@/lib/api";

// The Add / Edit event form. Plain strings all the way (an empty optional
// field means "none"); `toInput` turns it into what the backend validates, and
// `diffAgainst` keeps an edit down to the fields that really changed, so
// saving an untouched form can never alter anything.

export interface EventFormValue {
  title: string;
  date: string;
  endDate: string;
  startTime: string;
  endTime: string;
  kind: CalendarEventKind;
  course: string;
  location: string;
  weight: string;
}

const KIND_OPTIONS: { value: CalendarEventKind; label: string }[] = [
  { value: "exam", label: "Exam" },
  { value: "deadline", label: "Deadline" },
  { value: "class", label: "Class" },
  { value: "tutorial", label: "Tutorial" },
  { value: "study", label: "Study" },
];

export function emptyForm(date: string): EventFormValue {
  return {
    title: "",
    date,
    endDate: "",
    startTime: "",
    endTime: "",
    kind: "exam",
    course: "",
    location: "",
    weight: "",
  };
}

export function formFromEvent(event: CalendarEvent): EventFormValue {
  return {
    // `detail` is the full text when the view shows a shortened title.
    title: event.detail ?? event.title,
    date: event.date,
    endDate: event.end_date ?? "",
    startTime: event.start_time ?? "",
    endTime: event.end_time ?? "",
    kind: event.kind,
    course: event.course === "—" ? "" : event.course,
    location: event.location ?? "",
    weight: event.weight ?? "",
  };
}

const orNull = (s: string) => (s.trim() === "" ? null : s.trim());

export function toInput(v: EventFormValue): CalendarEventInput {
  return {
    title: v.title.trim(),
    date: v.date,
    kind: v.kind,
    course: v.course.trim().toUpperCase(),
    start_time: orNull(v.startTime),
    end_time: orNull(v.endTime),
    end_date: orNull(v.endDate),
    location: orNull(v.location),
    weight: orNull(v.weight),
  };
}

/** The fields of `next` that differ from `original` (what a PATCH should carry). */
export function diffAgainst(
  original: EventFormValue,
  next: EventFormValue,
): Partial<CalendarEventInput> {
  const a = toInput(original);
  const b = toInput(next);
  const changes: Partial<CalendarEventInput> = {};
  for (const key of Object.keys(b) as (keyof CalendarEventInput)[]) {
    if (a[key] !== b[key]) (changes as Record<string, unknown>)[key] = b[key];
  }
  return changes;
}

export function EventFormDialog({ title, initial, courseCodes, onSubmit, onClose, note }: {
  title: string; initial: EventFormValue; courseCodes: string[]; onClose: () => void;
  /** Resolve on success; a rejection's message is shown in the form. */
  onSubmit: (value: EventFormValue) => Promise<void>;
  /** A line under the title, e.g. where the event came from. */
  note?: string;
}) {
  const [value, setValue] = useState(initial), [saving, setSaving] = useState(false), [error, setError] = useState<string | null>(null);
  const codes = useId();
  const input = (key: keyof EventFormValue, more: InputHTMLAttributes<HTMLInputElement> = {}) => <input className="input" value={value[key]} onChange={(e) => setValue((v) => ({ ...v, [key]: e.target.value }))} {...more} />;
  const submit = async () => {
    setSaving(true); setError(null);
    try { await onSubmit(value); onClose(); } catch (e) { setError(plainError((e as Error).message)); setSaving(false); }
  };
  return (
    <Dialog title={title} onClose={onClose} testId="event-form">
      <form className="contents" onSubmit={(e) => { e.preventDefault(); if (value.title.trim() && value.date && !saving) void submit(); }}>
        {note && <p className="muted">{note}</p>}
        <Field label="Title">{input("title", { required: true, "data-autofocus": true } as InputHTMLAttributes<HTMLInputElement>)}</Field>
        <div className="field-row">
          <Field label="Date">{input("date", { type: "date", required: true })}</Field>
          <Field label="Until, if it lasts days">{input("endDate", { type: "date", min: value.date })}</Field>
        </div>
        <div className="field-row">
          <Field label="Starts (HKT)">{input("startTime", { type: "time" })}</Field>
          <Field label="Ends">{input("endTime", { type: "time" })}</Field>
        </div>
        <div className="field-row">
          <Field label="Kind">
            <select className="input" value={value.kind} onChange={(e) => setValue((v) => ({ ...v, kind: e.target.value as CalendarEventKind }))}>{KIND_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
          </Field>
          <Field label="Course">{input("course", { list: codes, placeholder: "COMP2119" })}</Field>
          <datalist id={codes}>{courseCodes.map((c) => <option key={c} value={c} />)}</datalist>
        </div>
        <div className="field-row">
          <Field label="Room (optional)">{input("location")}</Field>
          <Field label="Weight (optional)">{input("weight", { placeholder: "40%" })}</Field>
        </div>
        {error && <p role="alert" className="text-alarm">{error}</p>}
        <div className="actions"><Button type="submit" kind="solid" busy={saving} disabled={!value.title.trim() || !value.date}>Save event</Button><Button onClick={onClose}>Cancel</Button></div>
      </form>
    </Dialog>
  );
}
