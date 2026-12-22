// The actions whose card is laid out by hand. `shows` lists the inputs a card has a place for; the frame adds every other one.
import type { ReactNode } from "react";
import { TriangleAlert } from "lucide-react";
import { Field, Names, SomeNames, text, Verbatim, type Input } from "./parts";

export interface Body { shows: string[]; draw: (input: Input, who: string | null) => ReactNode }

const email: Body = {
  shows: ["to", "cc", "bcc", "subject", "body"],
  // Bcc is there even when empty: a recipient smuggled into it must not go unnoticed.
  draw: (i) => <><Names label="To" of={i.to} /><Names label="Cc" of={i.cc} /><Names label="Bcc" of={i.bcc} /><Field label="Subject">{text(i.subject) || "No subject"}</Field><Verbatim label="Body" testId="gate-email-body">{text(i.body)}</Verbatim></>,
};

const message: Body = {
  shows: ["recipient", "message"],
  draw: (i, who) => <><Field label="To">{who && `${who}, `}{text(i.recipient) || "Nobody"}</Field><Verbatim label="Message" testId="gate-message">{text(i.message)}</Verbatim></>,
};

const labels: Body = {
  shows: ["add_label_ids", "remove_label_ids"],
  draw: (i) => <><SomeNames label="Add" of={i.add_label_ids} /><SomeNames label="Remove" of={i.remove_label_ids} /></>,
};

const filter: Body = {
  shows: ["criteria", "add_label_ids", "remove_label_ids", "forward_to"],
  draw: (i, who) => <>
    <Verbatim label="Matches mail where">{text(i.criteria)}</Verbatim>
    {labels.draw(i, who)}
    {/* A filter that forwards mail sends everything it matches away from then on, so it is said loudly. */}
    {!!i.forward_to && <p className="gate-loud" data-testid="gate-forward"><TriangleAlert aria-hidden />Forwards matching mail to {text(i.forward_to)}</p>}
  </>,
};

/** Google's and Apple's calendar call the same things by different names. A change shows only what changes. */
const event: Body = {
  shows: ["title", "start", "end", "time_zone", "timezone", "calendar_id", "calendar_name", "location", "description", "notes", "attendees"],
  draw: (i) => {
    const row = (label: string, ...keys: string[]) => { const v = keys.map((k) => text(i[k])).find(Boolean); return v ? <Field label={label}>{v}</Field> : null; };
    const long = (label: string, key: string) => (i[key] ? <Verbatim label={label}>{text(i[key])}</Verbatim> : null);
    return <>{row("Title", "title")}{row("Start", "start")}{row("End", "end")}{row("Time zone", "time_zone", "timezone")}{row("Calendar", "calendar_name", "calendar_id")}{row("Place", "location")}<SomeNames label="Invites" of={i.attendees} />{long("Description", "description")}{long("Notes", "notes")}</>;
  },
};

const iphone: Body = {
  shows: ["goal", "button", "details", "run_id", "seq"],  // the last two only pin the answer to this very screen
  draw: (i) => <>
    <Field label="Job">{text(i.goal) || "Unknown"}</Field><Field label="Button">{text(i.button) || "Unknown"}</Field><Verbatim label="What the screen shows">{text(i.details)}</Verbatim>
    <p className="muted">Answer here on the Mac: unlocking the iPhone disconnects iPhone Mirroring.</p>
  </>,
};

export const BODIES: Record<string, Body> = {
  send_email: email, send_imessage: message, gmail_modify_labels: labels, gmail_create_filter: filter, iphone_confirm: iphone,
  google_calendar_create_event: event, google_calendar_update_event: event, calendar_create_event: event, calendar_update_event: event,
};
