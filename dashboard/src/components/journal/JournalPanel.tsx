// One entry a day, kept as a plain note in the Vault. Oni can read the journal and never writes in it: this page is the only
// thing that does. What you have not saved yet stays in this browser, per day, until you save it.
import { useState } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Confirm } from "@/components/ui/Dialog";
import { Page } from "@/components/ui/Page";
import { Refresh, Shown, plainError } from "@/components/ui/State";
import { deleteDiaryEntry, fetchDiaryEntries, saveDiaryEntry, type DiaryEntry } from "@/lib/api";
import { formatDayLong, toIso } from "@/lib/calendar";
import { usePanelData } from "@/lib/panel";
import { useRemembered } from "@/lib/remember";

export default function JournalPanel() {
  const today = toIso(new Date());
  const [day, setDay] = useState(today), [unsaved, setUnsaved] = useRemembered<Record<string, string>>("oni-journal-unsaved", {});
  const [saving, setSaving] = useState(false), [saved, setSaved] = useState<string | null>(null), [error, setError] = useState<string | null>(null), [deleting, setDeleting] = useState(false);
  const panel = usePanelData<DiaryEntry[]>(fetchDiaryEntries);
  const entry = panel.data?.find((e) => e.date === day), text = unsaved[day] ?? entry?.content ?? "", changed = day in unsaved && unsaved[day] !== (entry?.content ?? "");
  const keep = (date: string, value: string | null) => { const next = { ...unsaved }; if (value === null) delete next[date]; else next[date] = value; setUnsaved(next); };
  const open = (date: string) => { setDay(date); setError(null); setSaved(null); };

  const save = async () => {
    if (!text.trim() || !changed || saving) return;
    setSaving(true); setError(null);
    try {
      const done = await saveDiaryEntry(text.trim(), day);
      panel.set((all) => [done, ...all.filter((e) => e.date !== done.date)].sort((a, b) => (a.date < b.date ? 1 : -1)));
      keep(day, null); setSaved(day);
    } catch (e) { setError(`Not saved. ${plainError((e as Error).message)} Your words are kept in this browser.`); }
    finally { setSaving(false); }
  };

  return (
    <Page title="Journal" line="Oni can read this, and never writes in it." actions={<Refresh panel={panel} />}>
      <Shown panel={panel} what="The journal" rows={2} height="12rem">{(entries) => (
        <div className="journal">
          <section className="journal-write" aria-label="Entry">
            <div className="journal-head"><h2 data-testid="journal-editor-date">{formatDayLong(day)}</h2>{day !== today && <Button onClick={() => open(today)}>Back to today</Button>}</div>
            <textarea className="input" aria-label={`Journal for ${formatDayLong(day)}`} rows={14} placeholder="What happened today?" value={text} disabled={saving} data-testid="journal-entry-input" onChange={(e) => { keep(day, e.target.value); setSaved(null); }}
                      onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void save(); } }} />
            {error && <p role="alert" className="text-alarm">{error}</p>}
            <div className="actions">
              <Button kind="solid" busy={saving} disabled={!text.trim() || !changed} title="Save (Cmd Enter)" onClick={() => void save()} data-testid="journal-save-button">Save entry</Button>
              <span className="muted" role="status">{saved === day && !changed ? "Saved" : changed ? "Not saved yet" : ""}</span>
              {entry && <button type="button" className="link journal-delete" onClick={() => setDeleting(true)}><Trash2 aria-hidden />Delete this entry</button>}
            </div>
          </section>
          <section aria-label="Earlier entries">
            <h2 className="journal-list-title">Entries</h2>
            {entries.length === 0 ? <p className="muted">Nothing written yet. Today's entry will be the first.</p> : (
              <ul className="rows">{entries.map((e) => (
                <li key={e.date}><button type="button" className="row-main journal-row" aria-current={e.date === day || undefined} data-testid="journal-entry-row" onClick={() => open(e.date)}>
                  <strong>{e.date === today ? "Today" : formatDayLong(e.date)}{e.date in unsaved && unsaved[e.date] !== e.content && ", not saved yet"}</strong><span className="muted">{e.content.replace(/^#+ |\*\*|__|`/gm, "")}</span>
                </button></li>
              ))}</ul>
            )}
          </section>
        </div>
      )}</Shown>
      {deleting && entry && (
        <Confirm title="Delete this entry?" yes="Delete entry" onClose={() => setDeleting(false)} onYes={async () => { await deleteDiaryEntry(day); keep(day, null); panel.set((all) => all.filter((e) => e.date !== day)); open(today); }}>
          Your entry for {formatDayLong(day)} is removed from the Vault for good.
        </Confirm>
      )}
    </Page>
  );
}
