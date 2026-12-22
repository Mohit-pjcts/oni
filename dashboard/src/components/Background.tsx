import { useCallback, useEffect, useState } from "react";
import type { AlertEntry, AlertSettings, BriefEntry, BriefSettings, OniApi } from "../api";

const hours = Array.from({ length: 24 }, (_, i) => i);
const fmt = (h: number) => `${String(h).padStart(2, "0")}:00`;

/** The daily brief and the material-change alerts (both opt-in, read-only). Times are HKT. Automations have their own tab. */
export function Background({ api }: { api: OniApi }) {
  const [brief, setBrief] = useState<{ settings: BriefSettings; history: BriefEntry[] } | null>(null);
  const [alerts, setAlerts] = useState<{ settings: AlertSettings; history: AlertEntry[] } | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setBrief(await api.brief()); setAlerts(await api.alerts()); } catch (e) { setNote((e as Error).message); }
  }, [api]);
  useEffect(() => { void load(); }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>, done?: (r: any) => string) => {
    setBusy(label); setNote(null);
    try { const r = await fn(); if (done) setNote(done(r)); await load(); } catch (e) { setNote((e as Error).message); } finally { setBusy(null); }
  };

  const s = brief?.settings;
  return (
    <div className="background">
      {note && <div className="banner">{note}</div>}
      <section>
        <h2>Change alerts</h2>
        <p className="muted">Off until you turn it on. Texts your own phone when an Apple Calendar event is added, changed or removed, and shortly before one starts. Plain code, no AI, no tokens. The first check only records a baseline. Quiet hours hold alerts until morning.</p>
        {alerts && (
          <div className="row">
            <label><input type="checkbox" checked={alerts.settings.enabled} onChange={(e) => void act("alerts", () => api.patchAlerts({ enabled: e.target.checked }))} /> Enabled</label>
            <label>Heads-up <select value={alerts.settings.lead_minutes} onChange={(e) => void act("alerts", () => api.patchAlerts({ lead_minutes: Number(e.target.value) }))}>{[10, 15, 30, 60, 120].map((m) => <option key={m} value={m}>{m} min</option>)}</select></label>
            <button disabled={busy !== null} onClick={() => void act("check", () => api.checkAlerts(), (r) => `Checked: ${r.status}${r.error ? ` (${r.error})` : ""}`)}>{busy === "check" ? "Checking…" : "Check now"}</button>
            <button disabled={!alerts.history.length} onClick={() => void act("clear", () => api.clearAlerts())}>Clear history</button>
          </div>
        )}
        <ul className="facts">
          {alerts?.history.map((h) => (
            <li key={h.id} className="card"><small>{new Date(h.created_at * 1000).toLocaleString()} · {h.delivered ? "sent" : "not sent"}{h.note ? ` (${h.note})` : ""}</small><p style={{ whiteSpace: "pre-wrap" }}>{h.text}</p></li>
          ))}
        </ul>
      </section>

      <section>
        <h2>Daily brief</h2>
        <p className="muted">Off until you turn it on. Read-only: it reads your calendar, board, reminders and inbox, then texts a short cited summary to your own phone. Quiet hours are respected.</p>
        {s && (
          <div className="row">
            <label><input type="checkbox" checked={s.enabled} onChange={(e) => void act("brief", () => api.patchBrief({ enabled: e.target.checked }))} /> Enabled</label>
            <label>At <select value={s.hour} onChange={(e) => void act("brief", () => api.patchBrief({ hour: Number(e.target.value) }))}>{hours.map((h) => <option key={h} value={h}>{fmt(h)}</option>)}</select></label>
            <label>Quiet <select value={s.quiet_start} onChange={(e) => void act("brief", () => api.patchBrief({ quiet_start: Number(e.target.value) }))}>{hours.map((h) => <option key={h} value={h}>{fmt(h)}</option>)}</select> to <select value={s.quiet_end} onChange={(e) => void act("brief", () => api.patchBrief({ quiet_end: Number(e.target.value) }))}>{hours.map((h) => <option key={h} value={h}>{fmt(h)}</option>)}</select></label>
            <button className="primary" disabled={busy !== null} onClick={() => void act("run", () => api.runBrief(), (r) => r.status === "done" ? "Brief generated; see history." : `Brief ${r.status}: ${r.error ?? ""}`)}>{busy === "run" ? "Running…" : "Run now"}</button>
          </div>
        )}
        <ul className="facts">
          {brief?.history.map((h) => (
            <li key={h.id} className="card">
              <small>{new Date(h.created_at * 1000).toLocaleString()} · {h.delivered ? "sent" : "not sent"}{h.note ? ` (${h.note})` : ""}</small>
              <p style={{ whiteSpace: "pre-wrap" }}>{h.text || (h.note.startsWith("failed") ? "(the brief failed)" : "(nothing to report)")}</p>
              <div className="card-actions"><button onClick={() => void act("del", () => api.deleteBriefEntry(h.id))}>Delete</button></div>
            </li>
          ))}
        </ul>
      </section>

    </div>
  );
}
