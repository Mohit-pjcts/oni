import { useEffect, useState, type ReactNode } from "react";
import { TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { question, whyAsked } from "@/components/stream/say";
import type { InterruptPayload } from "@/lib/api";

// The approval card: a question, exactly what will happen, and two buttons that say what they do. The content is always the
// payload itself, in full and never paraphrased: a summary is the one thing this gate exists to prevent.

interface InterruptGateProps {
  payload: InterruptPayload;
  onApprove: () => void;
  onDecline: () => void;
  disabled?: boolean;
  /** It asks only because the Space read something untrusted: the action itself would not normally ask. */
  taintOnly?: boolean;
  /** Who a phone number or address belongs to, when this turn looked it up in Contacts. */
  who?: string | null;
}

function str(v: unknown, fallback = ""): string {
  return typeof v === "string" ? v : fallback;
}

function list(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

// Verbatim monospace block — the one primitive every renderer below reuses
// for actual content (body, description, criteria, etc.). No path through
// this component may paraphrase, truncate silently, or reformat content
// into prose.
function VerbatimBlock({ children, testId }: { children: React.ReactNode; testId?: string }) {
  return (
    <pre
      data-testid={testId}
      className="gate-verbatim"
    >
      {children}
    </pre>
  );
}

function Field({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="gate-field">
      <span>{label}</span> <span>{value}</span>
    </div>
  );
}

function AddressList({ label, addresses }: { label: string; addresses: string[] }) {
  return <Field label={label} value={addresses.length > 0 ? addresses.join(", ") : "Nobody"} />;
}

function EmailGateBody({ payload }: { payload: InterruptPayload }) {
  return (
    <div className="gate-fields">
      <AddressList label="To" addresses={list(payload.to)} />
      <AddressList label="Cc" addresses={list(payload.cc)} />
      {/* Bcc rendered ALWAYS, even empty — smuggling a recipient into bcc
          must never hide it by being visually absent. STEPS.md 63. */}
      <AddressList label="Bcc" addresses={list(payload.bcc)} />
      <Field label="Subject" value={str(payload.subject)} />
      <div>
        <span className="gate-label">Body</span>
        <VerbatimBlock testId="interrupt-email-body">{str(payload.body)}</VerbatimBlock>
      </div>
    </div>
  );
}

function LabelModifyGateBody({ payload }: { payload: InterruptPayload }) {
  const message = (payload.message as Record<string, unknown>) ?? {};
  return (
    <div className="gate-fields">
      <Field label="From" value={str(message.from, str(message.raw, "(unknown)"))} />
      <Field label="Subject" value={str(message.subject)} />
      <AddressList label="Add labels" addresses={list(payload.add_label_ids)} />
      <AddressList label="Remove labels" addresses={list(payload.remove_label_ids)} />
    </div>
  );
}

function eventFields(event: Record<string, unknown>) {
  return {
    title: str(event.title, "(no title)"),
    start: str(event.start, "(unknown)"),
    end: str(event.end, "(unknown)"),
    timezone: str(event.timezone, "(unspecified)"),
    location: str(event.location),
    description: str(event.description),
    attendees: Array.isArray(event.attendees) ? event.attendees : [],
  };
}

function EventFields({ event, testId }: { event: Record<string, unknown>; testId?: string }) {
  const f = eventFields(event);
  return (
    <div className="gate-fields" data-testid={testId}>
      <Field label="Title" value={f.title} />
      <Field label="Start" value={f.start} />
      <Field label="End" value={f.end} />
      <Field label="Timezone" value={f.timezone} />
      {f.location && <Field label="Location" value={f.location} />}
      <Field
        label="Attendees"
        value={
          f.attendees.length > 0
            ? f.attendees
                .map((a) =>
                  a && typeof a === "object"
                    ? String((a as Record<string, unknown>).email ?? a)
                    : String(a),
                )
                .join(", ")
            : "(none)"
        }
      />
      {f.description && (
        <div>
          <span className="gate-label">Description</span>
          <VerbatimBlock>{f.description}</VerbatimBlock>
        </div>
      )}
    </div>
  );
}

function CreateEventGateBody({ payload }: { payload: InterruptPayload }) {
  return <EventFields event={payload} testId="interrupt-event-fields" />;
}

function UpdateEventGateBody({ payload }: { payload: InterruptPayload }) {
  const current = (payload.current as Record<string, unknown>) ?? {};
  const changes = (payload.changes as Record<string, unknown>) ?? {};
  return (
    <div className="gate-fields">
      <div>
        <p className="gate-label">Current</p>
        <EventFields event={current} testId="interrupt-event-current" />
      </div>
      <div>
        <p className="gate-label">Requested changes</p>
        <VerbatimBlock testId="interrupt-event-changes">
          {JSON.stringify(changes, null, 2)}
        </VerbatimBlock>
      </div>
    </div>
  );
}

function DeleteEventGateBody({ payload }: { payload: InterruptPayload }) {
  const event = (payload.event as Record<string, unknown>) ?? {};
  return <EventFields event={event} testId="interrupt-event-fields" />;
}

function CreateFilterGateBody({ payload }: { payload: InterruptPayload }) {
  const criteria = (payload.criteria as Record<string, unknown>) ?? {};
  const action = (payload.resulting_action as Record<string, unknown>) ?? {};
  const forwardTo = typeof action.forward_to === "string" ? action.forward_to : null;
  return (
    <div className="gate-fields">
      <div>
        <span className="gate-label">Matches mail where</span>
        <VerbatimBlock testId="interrupt-filter-criteria">
          {JSON.stringify(criteria, null, 2)}
        </VerbatimBlock>
      </div>
      <AddressList label="Add labels" addresses={list(action.add_labels)} />
      <AddressList label="Remove labels" addresses={list(action.remove_labels)} />
      {/* This is the exfiltration field — rendered loudly and unconditionally
          whenever set, never buried in a generic action dump. STEPS.md 64. */}
      {forwardTo && (
        <div
          data-testid="interrupt-filter-forward"
          className="gate-loud"
        >
          <TriangleAlert aria-hidden /> Forwards matching mail to: {forwardTo}
        </div>
      )}
    </div>
  );
}

function DeleteFilterGateBody({ payload }: { payload: InterruptPayload }) {
  return <VerbatimBlock testId="interrupt-filter-verbatim">{str(payload.filter)}</VerbatimBlock>;
}

// Apple Calendar (mac_tools.py, Phase 13) event fields — a DIFFERENT shape
// from Google's `eventFields` above (no attendees array; a `calendar_name`
// on create vs. a bare `calendar` key inside `current` on update, since that
// dict is `_calendar_get_event`'s read-back, not the create payload).
function appleEventFields(event: Record<string, unknown>) {
  return {
    calendarName: str(event.calendar_name ?? event.calendar, "(unspecified)"),
    title: str(event.title, "(no title)"),
    start: str(event.start, "(unknown)"),
    end: str(event.end, "(unknown)"),
    timezone: str(event.timezone, "(unspecified)"),
    location: str(event.location),
    description: str(event.description),
  };
}

function AppleEventFields({ event, testId }: { event: Record<string, unknown>; testId?: string }) {
  const f = appleEventFields(event);
  return (
    <div className="gate-fields" data-testid={testId}>
      <Field label="Calendar" value={f.calendarName} />
      <Field label="Title" value={f.title} />
      <Field label="Start" value={f.start} />
      <Field label="End" value={f.end} />
      <Field label="Timezone" value={f.timezone} />
      {f.location && <Field label="Location" value={f.location} />}
      {f.description && (
        <div>
          <span className="gate-label">Description</span>
          <VerbatimBlock>{f.description}</VerbatimBlock>
        </div>
      )}
    </div>
  );
}

function AppleCalendarCreateEventGateBody({ payload }: { payload: InterruptPayload }) {
  return <AppleEventFields event={payload} testId="interrupt-apple-event-fields" />;
}

function AppleCalendarUpdateEventGateBody({ payload }: { payload: InterruptPayload }) {
  const current = (payload.current as Record<string, unknown>) ?? {};
  const changes = (payload.changes as Record<string, unknown>) ?? {};
  return (
    <div className="gate-fields">
      <div>
        <p className="gate-label">Current</p>
        <AppleEventFields event={current} testId="interrupt-apple-event-current" />
      </div>
      <div>
        <p className="gate-label">Requested changes</p>
        <VerbatimBlock testId="interrupt-apple-event-changes">
          {JSON.stringify(changes, null, 2)}
        </VerbatimBlock>
      </div>
    </div>
  );
}

// mac_tools.py's run_shortcut — every Shortcut name is gated the same way
// regardless of what it sounds like, since the tool can't see what a
// Shortcut actually does (its own docstring). Voice-approvable (no
// voice_approvable key means the default True — see the eyebrow badge
// below), unlike every other renderer on this page.
function RunShortcutGateBody({ payload }: { payload: InterruptPayload }) {
  return <Field label="Shortcut" value={str(payload.name, "(unnamed)")} />;
}

// supervisor.py's request_gated_action_confirmation — an UPFRONT
// confirmation carries only `action` + the supervisor's own `summary`, not
// the action's real fields (those don't exist yet: the specialist builds
// them after approval). Showing the action's own renderer here instead
// rendered empty fields ("To: (unknown)", a blank message) and hid the one
// thing the user was actually being asked to approve.
function UpfrontSummaryGateBody({ payload }: { payload: InterruptPayload }) {
  return (
    <div>
      <span className="gate-label">
        What will happen (the assistant's own description):
      </span>
      <VerbatimBlock testId="interrupt-upfront-summary">{str(payload.summary)}</VerbatimBlock>
    </div>
  );
}

// mac_tools.py's send_imessage (Phase 22) — same verbatim-content
// requirement as EmailGateBody: the real recipient and message text, no
// paraphrase. voice_approvable: False (mac_tools.py), same tier as email.
function IMessageGateBody({ payload }: { payload: InterruptPayload }) {
  return (
    <div className="gate-fields">
      <Field label="To" value={typeof payload.who === "string" ? `${payload.who}, ${str(payload.recipient)}` : str(payload.recipient, "(unknown)")} />
      <div>
        <span className="gate-label">Message</span>
        <VerbatimBlock testId="interrupt-imessage-body">{str(payload.message)}</VerbatimBlock>
      </div>
    </div>
  );
}

// mac_tools.py's/disk_tools.py's write_disk_file/delete_disk_file (Phase
// 23) — the largest security-model change in this project's history
// (PLAN.md's own Phase 23 entry). Same verbatim-content requirement as
// every other gated tool: the real path, and the real previous/new
// content (or current content, for delete), never paraphrased.
function WriteDiskFileGateBody({ payload }: { payload: InterruptPayload }) {
  const existed = payload.existed === true;
  const previous = typeof payload.previous_content === "string" ? payload.previous_content : null;
  return (
    <div className="gate-fields">
      <Field label="Path" value={str(payload.path, "(unknown)")} />
      <Field
        label="Already exists"
        value={existed ? "Yes — will be OVERWRITTEN" : "No — new file"}
      />
      {existed && previous !== null && (
        <div>
          <span className="gate-label">Current content</span>
          <VerbatimBlock testId="interrupt-disk-file-previous">{previous}</VerbatimBlock>
        </div>
      )}
      <div>
        <span className="gate-label">New content</span>
        <VerbatimBlock testId="interrupt-disk-file-new">{str(payload.new_content)}</VerbatimBlock>
      </div>
    </div>
  );
}

function DeleteDiskFileGateBody({ payload }: { payload: InterruptPayload }) {
  return (
    <div className="gate-fields">
      <Field label="Path" value={str(payload.path, "(unknown)")} />
      <div>
        <span className="gate-label">Current content</span>
        <VerbatimBlock testId="interrupt-disk-file-delete-content">
          {str(payload.content)}
        </VerbatimBlock>
      </div>
    </div>
  );
}

// stage.py's iphone (PLAN.md Phase 34): the button the run would tap, what
// the final screen shows (the model's own reading of it, verbatim), and the
// picture of that screen itself, so the user judges the real screen rather
// than only a description of it.
function IPhoneFinalTapGateBody({ payload }: { payload: InterruptPayload }) {
  const shot = str(payload.screenshot);
  return (
    <div className="gate-fields">
      <Field label="Job" value={str(payload.goal, "(unknown)")} />
      <Field label="Button" value={str(payload.button, "(unknown)")} />
      <div>
        <span className="gate-label">What the screen shows</span>
        <VerbatimBlock testId="interrupt-iphone-details">{str(payload.details)}</VerbatimBlock>
      </div>
      {shot.startsWith("data:image/") && (
        <img
          src={shot}
          alt="The iPhone's final screen"
          data-testid="interrupt-iphone-screen"
          className="gate-screen"
        />
      )}
      <p className="muted">
        Answer here on the Mac: unlocking the iPhone disconnects iPhone Mirroring.
      </p>
    </div>
  );
}

// supervisor.py's propose_workflow (PLAN.md Phase 25) — ONE confirmation
// bundling 2+ gated actions across specialists, decision D2's own
// tradeoff: this card shows the SUPERVISOR's own summary of each step,
// not necessarily byte-identical to what the specialist ends up actually
// constructing (same accepted gap as every single-action upfront
// confirmation already has — see supervisor.py's module docstring).
// Every step rendered verbatim, in order, with its owning specialist —
// no step may be summarized away or collapsed.
function WorkflowPlanGateBody({ payload }: { payload: InterruptPayload }) {
  const steps = Array.isArray(payload.steps) ? (payload.steps as Record<string, unknown>[]) : [];
  return (
    <div className="gate-fields" data-testid="interrupt-workflow-steps">
      <Field label="Goal" value={str(payload.goal, "(none)")} />
      <div className="gate-fields">
        {steps.map((step, i) => (
          <div
            key={i}
            className="gate-step"
            data-testid={`interrupt-workflow-step-${i}`}
          >
            <p>
              <strong>{`${i + 1}. ${str(step.action, "(unknown action)")}`}</strong>
              {typeof step.specialist === "string" && step.specialist && <span className="muted"> by {step.specialist}</span>}
            </p>
            <VerbatimBlock testId={`interrupt-workflow-step-${i}-summary`}>
              {str(step.summary)}
            </VerbatimBlock>
          </div>
        ))}
      </div>
    </div>
  );
}

const ACTION_BODIES: Record<string, (props: { payload: InterruptPayload }) => React.ReactElement> =
  {
    send_email: EmailGateBody,
    modify_gmail_labels: LabelModifyGateBody,
    create_calendar_event: CreateEventGateBody,
    update_calendar_event: UpdateEventGateBody,
    delete_calendar_event: DeleteEventGateBody,
    create_gmail_filter: CreateFilterGateBody,
    delete_gmail_filter: DeleteFilterGateBody,
    run_shortcut: RunShortcutGateBody,
    calendar_create_event: AppleCalendarCreateEventGateBody,
    calendar_update_event: AppleCalendarUpdateEventGateBody,
    send_imessage: IMessageGateBody,
    write_disk_file: WriteDiskFileGateBody,
    delete_disk_file: DeleteDiskFileGateBody,
    propose_workflow: WorkflowPlanGateBody,
    iphone_final_tap: IPhoneFinalTapGateBody,
  };

const HIDDEN = new Set(["action", "reason", "voice_approvable", "spoken_prompt", "who"]);
const words = (key: string) => { const w = key.replace(/_/g, " "); return w.charAt(0).toUpperCase() + w.slice(1); };

/** A tool without a renderer of its own: every input it would be called with, by name, in full. */
function AnyGateBody({ payload }: { payload: InterruptPayload }) {
  const rows = Object.entries(payload).filter(([k]) => !HIDDEN.has(k));
  if (!rows.length) return null;
  return (
    <div className="gate-fields">
      {rows.map(([k, v]) => {
        const text = typeof v === "string" ? v : JSON.stringify(v, null, 2);
        return text.length > 60 || text.includes("\n") ? <div key={k}><span className="gate-label">{words(k)}</span><VerbatimBlock>{text}</VerbatimBlock></div> : <Field key={k} label={words(k)} value={text} />;
      })}
    </div>
  );
}

export function InterruptGate({ payload, onApprove, onDecline, disabled, taintOnly = false, who }: InterruptGateProps) {
  const action = typeof payload.action === "string" ? payload.action : "action";
  // An upfront confirmation (a `summary`, outside a workflow plan) shows that summary: the action's own fields don't exist yet.
  const upfront = typeof payload.summary === "string" && action !== "propose_workflow";
  const Body: (props: { payload: InterruptPayload }) => ReactNode = upfront ? UpfrontSummaryGateBody : ACTION_BODIES[action] ?? AnyGateBody;
  const ask = question(action, payload);
  const why = typeof payload.reason === "string" || taintOnly ? whyAsked(String(payload.reason ?? ""), taintOnly) : null;
  // One press, one answer: the buttons rest until the question goes away, and come back if the answer never arrived.
  const [answered, setAnswered] = useState<"yes" | "no" | null>(null);
  useEffect(() => { if (!answered) return; const id = setTimeout(() => setAnswered(null), 8000); return () => clearTimeout(id); }, [answered]);
  const answer = (which: "yes" | "no") => { if (answered) return; setAnswered(which); (which === "yes" ? onApprove : onDecline)(); };
  return (
    <section className="gate" data-testid="interrupt-gate" aria-label={ask.title}>
      <h4>{ask.title}</h4>
      <div className="gate-body"><Body payload={{ ...payload, who: who ?? undefined }} /></div>
      {why && <p className="gate-why">{why}</p>}
      <div className="actions">
        <Button kind="primary" onClick={() => answer("yes")} busy={answered === "yes"} disabled={disabled || !!answered}>{ask.yes}</Button>
        <Button onClick={() => answer("no")} busy={answered === "no"} disabled={disabled || !!answered}>{ask.no}</Button>
      </div>
    </section>
  );
}
