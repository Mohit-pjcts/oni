// The daily brief and the calendar alerts: both off until you turn them on, both only ever text your own phone. Times are HKT.
import { useState, type ReactNode } from "react";
import type { AlertEntry, AlertSettings, BriefEntry, BriefSettings, OniApi } from "@/api";
import { Button } from "@/components/ui/Button";
import { Confirm } from "@/components/ui/Dialog";
import { Field, Switch } from "@/components/ui/Field";
import { Page } from "@/components/ui/Page";
import { Refresh, Shown, plainError } from "@/components/ui/State";
import { oni } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { dayTime } from "@/lib/relativeTime";

export const HOURS = Array.from({ length: 24 }, (_, i) => i);
export const clockHour = (h: number) => `${String(h).padStart(2, "0")}:00`;
const LEADS = [10, 15, 30, 60, 120];

interface Data { brief: { settings: BriefSettings; history: BriefEntry[] }; alerts: { settings: AlertSettings; history: AlertEntry[] } }

function Hour({ label, value, onChange }: { label: string; value: number; onChange: (h: number) => void }) {
  return <Field label={label}><select className="input" value={value} onChange={(e) => onChange(Number(e.target.value))}>{HOURS.map((h) => <option key={h} value={h}>{clockHour(h)}</option>)}</select></Field>;
}

function Entry({ entry, empty, children }: { entry: BriefEntry | AlertEntry; empty: string; children?: ReactNode }) {
  const failed = entry.note.startsWith("failed");
  return (
    <li className="card">
      <p className="entry-head"><strong>{dayTime(entry.created_at)}</strong><span className="badge" data-tone={failed ? "bad" : undefined}>{entry.delivered ? "Sent" : "Not sent"}</span>{entry.note && <span className="muted">{entry.note.charAt(0).toUpperCase() + entry.note.slice(1)}</span>}{children}</p>
      <p className="entry-text">{entry.text || (failed ? "(the brief failed)" : empty)}</p>
    </li>
  );
}

export default function Background({ api = oni }: { api?: OniApi }) {
  const panel = usePanelData<Data>(async () => { const [brief, alerts] = await Promise.all([api.brief(), api.alerts()]); return { brief, alerts }; });
  const [note, setNote] = useState<{ text: string; bad?: boolean } | null>(null), [busy, setBusy] = useState<string | null>(null), [clearing, setClearing] = useState(false);

  const act = async (label: string, fn: () => Promise<string | void>) => {
    setBusy(label); setNote(null);
    try { const text = await fn(); if (text) setNote({ text }); } catch (e) { setNote({ text: plainError((e as Error).message), bad: true }); }
    finally { setBusy(null); void panel.reload(); }
  };
  // The switch or the time changes under your finger; a refusal puts it back when the page is read again.
  const setBrief = (patch: Partial<BriefSettings>) => { panel.set((d) => ({ ...d, brief: { ...d.brief, settings: { ...d.brief.settings, ...patch } } })); void act("save", async () => { await api.patchBrief(patch); }); };
  const setAlerts = (patch: Partial<AlertSettings>) => { panel.set((d) => ({ ...d, alerts: { ...d.alerts, settings: { ...d.alerts.settings, ...patch } } })); void act("save", async () => { await api.patchAlerts(patch); }); };

  return (
    <Page title="Brief & alerts" line="Texts Oni sends to your own phone, and to nobody else." actions={<Refresh panel={panel} />}>
      {note && <p className="page-note" data-tone={note.bad ? "bad" : undefined} role={note.bad ? "alert" : "status"}>{note.text}</p>}
      <Shown panel={panel} what="The brief and the alerts" rows={2} height="16rem">{({ brief, alerts }) => (
        <div className="two-up">
          <section aria-labelledby="brief-title">
            <h2 id="brief-title">Daily brief</h2>
            <p className="muted">A short summary of your calendar, board, reminders and inbox, once a day. It only reads.</p>
            <Switch label={brief.settings.enabled ? "On" : "Off"} aria-label="Daily brief" checked={brief.settings.enabled} onChange={(e) => setBrief({ enabled: e.target.checked })} />
            <div className="field-row">
              <Hour label="Sent at (HKT)" value={brief.settings.hour} onChange={(hour) => setBrief({ hour })} />
              <Hour label="Quiet from" value={brief.settings.quiet_start} onChange={(quiet_start) => setBrief({ quiet_start })} />
              <Hour label="Quiet until" value={brief.settings.quiet_end} onChange={(quiet_end) => setBrief({ quiet_end })} />
            </div>
            <div className="actions"><Button busy={busy === "run"} disabled={busy !== null} onClick={() => void act("run", async () => { const r = await api.runBrief(); if (r.status !== "done") throw new Error(`The brief didn't finish: ${r.error ?? r.status}`); return "The brief is ready. It is the first one below."; })}>{busy === "run" ? "Writing the brief" : "Write one now"}</Button></div>
            <h3>Earlier briefs</h3>
            {brief.history.length === 0 ? <p className="muted">None yet.</p> : (
              <ul className="entries">{brief.history.map((h) => (
                <Entry key={h.id} entry={h} empty="(nothing to report)"><button type="button" className="link" aria-label={`Delete the brief of ${dayTime(h.created_at)}`} onClick={() => void act("del", () => api.deleteBriefEntry(h.id))}>Delete</button></Entry>
              ))}</ul>
            )}
          </section>
          <section aria-labelledby="alerts-title">
            <h2 id="alerts-title">Calendar alerts</h2>
            <p className="muted">A text when an event in Apple Calendar is added, changed or removed, and shortly before one starts. No AI is used. The first check only takes note of what is there. In quiet hours alerts wait until morning.</p>
            <Switch label={alerts.settings.enabled ? "On" : "Off"} aria-label="Calendar alerts" checked={alerts.settings.enabled} onChange={(e) => setAlerts({ enabled: e.target.checked })} />
            <div className="field-row">
              <Field label="Before an event starts"><select className="input" value={alerts.settings.lead_minutes} onChange={(e) => setAlerts({ lead_minutes: Number(e.target.value) })}>{[...new Set([...LEADS, alerts.settings.lead_minutes])].sort((a, b) => a - b).map((m) => <option key={m} value={m}>{m < 60 ? `${m} minutes` : m === 60 ? "1 hour" : `${m / 60} hours`}</option>)}</select></Field>
            </div>
            <div className="actions"><Button busy={busy === "check"} disabled={busy !== null} onClick={() => void act("check", async () => { const r = await api.checkAlerts(); if (r.error) throw new Error(`The check failed: ${r.error}`); return r.lines ? `Checked. ${r.lines} ${r.lines === 1 ? "change" : "changes"} found.` : "Checked. Nothing has changed."; })}>{busy === "check" ? "Checking" : "Check now"}</Button></div>
            <h3>Earlier alerts{alerts.history.length > 0 && <button type="button" className="link" onClick={() => setClearing(true)}>Clear</button>}</h3>
            {alerts.history.length === 0 ? <p className="muted">None yet.</p> : <ul className="entries">{alerts.history.map((h) => <Entry key={h.id} entry={h} empty="(nothing to report)" />)}</ul>}
          </section>
        </div>
      )}</Shown>
      {clearing && <Confirm title="Clear the earlier alerts?" yes="Clear alerts" onClose={() => setClearing(false)} onYes={async () => { await api.clearAlerts(); void panel.reload(); }}>The list of past alerts is deleted. New ones still arrive.</Confirm>}
    </Page>
  );
}
