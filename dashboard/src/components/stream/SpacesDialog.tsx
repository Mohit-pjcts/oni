// Every Space in one place: open one, make one, put one away, and see what Oni has learned to file there.
import { useEffect, useState } from "react";
import { Archive, ArchiveRestore, Lightbulb, Plus } from "lucide-react";
import { Button, IconButton } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { Loading, plainError } from "@/components/ui/State";
import { NO_SPACE, streamApi, type Example } from "@/lib/stream";
import { spaceLabel } from "./SpaceChip";
import type { TabSpace } from "./SpaceTabs";

const DAY = 86_400;
const used = (s: TabSpace, now = Date.now() / 1000) => {
  if (s.running) return s.queued ? `Working, ${s.queued} waiting` : "Working now";
  if (s.last_at === null) return "Not used yet";
  const days = Math.floor((now - s.last_at) / DAY);
  return days < 1 ? "Used today" : days === 1 ? "Used yesterday" : `Used ${days} days ago`;
};

export function SpacesDialog({ all, onOpen, onCreate, onArchive, onRefresh, onClose }: {
  all: TabSpace[]; onOpen: (id: string) => void; onCreate: (name: string, description: string) => Promise<void>;
  onArchive: (id: string) => Promise<void> | void; onRefresh: () => Promise<void> | void; onClose: () => void;
}) {
  const [creating, setCreating] = useState(false), [learned, setLearned] = useState<string | null>(null);
  const [name, setName] = useState(""), [desc, setDesc] = useState(""), [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const active = all.filter((s) => s.status !== "archived"), archived = all.filter((s) => s.status === "archived");
  const attempt = async (what: () => Promise<unknown> | unknown) => { setBusy(true); setError(null); try { await what(); } catch (e) { setError(plainError((e as Error).message)); } finally { setBusy(false); } };

  if (creating) return (
    <Dialog title="New Space" onClose={onClose}>
      <form className="contents" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void attempt(async () => { await onCreate(name.trim(), desc.trim()); onClose(); }); }}>
        <Field label="Name"><input data-autofocus className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Portuguese Study" /></Field>
        <Field label="What it's for" help="Oni uses this to file messages here."><input className="input" value={desc} onChange={(e) => setDesc(e.target.value)} /></Field>
        {error && <p role="alert" className="text-alarm">{error}</p>}
        <div className="actions"><Button type="submit" kind="solid" busy={busy} disabled={!name.trim()}>Create Space</Button><Button onClick={() => setCreating(false)}>Back</Button></div>
      </form>
    </Dialog>
  );
  return (
    <Dialog title="Spaces" onClose={onClose} testId="space-picker">
      <div><Button onClick={() => { setError(null); setCreating(true); }}><Plus aria-hidden />New Space</Button></div>
      <ul className="rows">
        {active.map((s) => (
          <li key={s.id}>
            <div className="row">
              <button type="button" data-autofocus={s === active[0] || undefined} className="row-main" onClick={() => { onOpen(s.id); onClose(); }}><strong>{spaceLabel(s.id)}</strong><span className="muted">{used(s)}</span></button>
              <IconButton label={`What Oni has learned to file in ${spaceLabel(s.id)}`} aria-expanded={learned === s.id} onClick={() => setLearned(learned === s.id ? null : s.id)}><Lightbulb aria-hidden /></IconButton>
              {s.id !== NO_SPACE && <IconButton label={`Archive ${s.id}. Its notes and files stay`} disabled={busy} onClick={() => void attempt(() => onArchive(s.id))}><Archive aria-hidden /></IconButton>}
            </div>
            {learned === s.id && <Learned id={s.id} />}
          </li>
        ))}
      </ul>
      {error && <p role="alert" className="text-alarm">{error}</p>}
      {archived.length > 0 && (
        <details className="fold-section">
          <summary>{archived.length === 1 ? "1 archived Space" : `${archived.length} archived Spaces`}</summary>
          <ul className="rows">
            {archived.map((s) => (
              <li key={s.id}>
                <div className="row">
                  <button type="button" className="row-main" aria-expanded={learned === s.id} onClick={() => setLearned(learned === s.id ? null : s.id)}><strong>{s.id}</strong><span className="muted">{used(s)}</span></button>
                  <IconButton label={`Reopen ${s.id}`} disabled={busy} onClick={() => void attempt(async () => { await streamApi.setStatus(s.id, "active"); await onRefresh(); })}><ArchiveRestore aria-hidden /></IconButton>
                </div>
                {learned === s.id && <Learned id={s.id} />}
              </li>
            ))}
          </ul>
        </details>
      )}
    </Dialog>
  );
}

/** Messages Oni compares new ones with to pick a Space. Forgetting one changes where the next like it goes. */
function Learned({ id }: { id: string }) {
  const [rows, setRows] = useState<Example[] | null>(null), [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    streamApi.examples(id).then((r) => { if (live) setRows(r); }, (e) => { if (live) setError(plainError((e as Error).message)); });
    return () => { live = false; };
  }, [id]);
  return (
    <div className="learned">
      {error && <p role="alert" className="text-alarm">{error}</p>}
      {!rows && !error && <Loading what="the examples" rows={2} height="2rem" />}
      {rows?.length === 0 && <p className="muted">Nothing learned yet. Moving a message here teaches Oni.</p>}
      {rows?.map((r) => (
        <div key={r.id} className="learned-row"><span>{r.text}</span>
          <button type="button" className="link" onClick={() => void streamApi.forget(r.id).then(() => setRows((x) => x!.filter((y) => y.id !== r.id)), (e) => setError(plainError((e as Error).message)))}>Forget</button></div>
      ))}
    </div>
  );
}
