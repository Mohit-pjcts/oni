// The filters above the conversation: All, plus a tab for each Space that is busy or was used in the last hour (they open themselves),
// pinned ones, and a `+` picker for every Space. A tab is a filtered view of the one Stream.
import { useEffect, useMemo, useRef, useState } from "react";
import { SpaceSettings } from "./SpaceSettings";
import { Archive, BookOpen, Pin, PinOff, Plus, TriangleAlert, X } from "lucide-react";
import { NO_SPACE, type SpaceInfo, type SpaceState } from "@/lib/stream";
import { spaceLabel } from "./SpaceChip";

const KEY = "oni-space-tabs";
const HOUR = 3600;

interface Saved { pinned: string[]; closed: Record<string, number> }
function load(): Saved {
  try { const v = JSON.parse(localStorage.getItem(KEY) ?? ""); return { pinned: Array.isArray(v.pinned) ? v.pinned : [], closed: v.closed ?? {} }; }
  catch { return { pinned: [], closed: {} }; }
}

export interface TabSpace { id: string; running: boolean; queued: number; tainted: string[]; last_at: number | null; status: string }

/** Which Space tabs are open: pinned, or active (running, queued, used in the last hour) unless closed since. */
export function openTabs(all: TabSpace[], saved: Saved, now: number): string[] {
  const out: string[] = [];
  for (const s of all) {
    if (s.status === "archived") continue;
    const pinned = saved.pinned.includes(s.id);
    const recent = s.last_at !== null && now - s.last_at < HOUR;
    const busy = s.running || s.queued > 0;
    const closedAt = saved.closed[s.id];
    const reopened = closedAt === undefined || (s.last_at ?? 0) > closedAt;  // new activity since it was closed
    if (pinned || ((busy || recent) && reopened)) out.push(s.id);
  }
  return out;
}

export function SpaceTabs({ spaces, none, active, onSelect, onCreate, onArchive, onRefresh }: {
  spaces: SpaceInfo[]; none: SpaceState | null; active: string; onSelect: (tab: string) => void;
  onRefresh: () => void; onCreate: (name: string, description: string) => Promise<void>; onArchive: (id: string) => void;
}) {
  const [saved, setSaved] = useState<Saved>(load);
  const [picker, setPicker] = useState(false);
  const [details, setDetails] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const save = (s: Saved) => { setSaved(s); try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* not persisted */ } };

  const all: TabSpace[] = useMemo(() => [
    ...spaces.map((s) => ({ id: s.id, running: s.running, queued: s.queued, tainted: s.tainted, last_at: s.last_at, status: s.status })),
    ...(none ? [{ id: NO_SPACE, running: none.running, queued: none.queued, tainted: none.tainted, last_at: none.last_at, status: "active" }] : []),
  ], [spaces, none]);
  const byId = useMemo(() => new Map(all.map((s) => [s.id, s])), [all]);
  const tabs = openTabs(all, saved, Date.now() / 1000);
  if (active !== "all" && !tabs.includes(active) && byId.has(active)) tabs.push(active);

  useEffect(() => {
    if (!picker) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) { setPicker(false); setCreating(false); } };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [picker]);

  const close = (id: string) => {
    const closed = { ...saved.closed, [id]: Date.now() / 1000 };
    save({ pinned: saved.pinned.filter((p) => p !== id), closed });
    if (active === id) onSelect("all");
  };
  const togglePin = (id: string) => save(saved.pinned.includes(id) ? { ...saved, pinned: saved.pinned.filter((p) => p !== id) } : { ...saved, pinned: [...saved.pinned, id] });
  const open = (id: string) => { const closed = { ...saved.closed }; delete closed[id]; save({ ...saved, closed }); onSelect(id); setPicker(false); };

  const anyBusy = all.some((s) => s.running);
  return (
    <div className="space-tabs" data-testid="space-tabs">
      <div className="space-tabs-row" role="tablist" aria-label="Spaces">
        <Tab id="all" label="All" active={active === "all"} running={anyBusy} queued={0} tainted={false} onSelect={onSelect} />
        {tabs.map((id) => {
          const s = byId.get(id)!;
          return (
            <Tab key={id} id={id} label={spaceLabel(id)} active={active === id} running={s.running} queued={s.queued} tainted={s.tainted.length > 0}
                 pinned={saved.pinned.includes(id)} onSelect={onSelect} onClose={() => close(id)} onPin={() => togglePin(id)} />
          );
        })}
      </div>
      <div ref={box} className="relative shrink-0" onKeyDown={(e) => { if (e.key === "Escape") { setPicker(false); setCreating(false); } }}>
        <button type="button" className="icon-button" onClick={() => setPicker((p) => !p)} aria-label="Open a Space" aria-expanded={picker} title="Open a Space"><Plus aria-hidden /></button>
        {picker && (
          <div className="menu space-picker" data-testid="space-picker">
            {!creating ? (
              <>
                {all.filter((s) => s.status !== "archived").map((s) => (
                  <div key={s.id} className="space-picker-row">
                    <button type="button" onClick={() => open(s.id)}><span>{spaceLabel(s.id)}</span></button>
                    <button type="button" className="icon-button" title="What Oni has learned to file here" aria-label={`Learned examples for ${spaceLabel(s.id)}`} onClick={() => setDetails(details === s.id ? null : s.id)}><BookOpen aria-hidden /></button>
                    {s.id !== NO_SPACE && <button type="button" className="icon-button" title={`Archive ${s.id}: notes and files stay`} aria-label={`Archive ${s.id}`} onClick={() => { onArchive(s.id); setPicker(false); }}><Archive aria-hidden /></button>}
                  </div>
                ))}
                {all.some((s) => s.status === "archived") && <details>
                  <summary>Archived Spaces</summary>
                  {all.filter((s) => s.status === "archived").map((s) => <button type="button" key={s.id} onClick={() => setDetails(s.id)}>{s.id}</button>)}
                </details>}
                {details && <SpaceSettings key={details} id={details} archived={byId.get(details)?.status === "archived"} onChange={onRefresh} />}
                <button type="button" className="space-picker-new" onClick={() => setCreating(true)}>New Space</button>
              </>
            ) : (
              <form onSubmit={(e) => {
                e.preventDefault();
                if (!name.trim()) return;
                setErr(null);
                onCreate(name.trim(), desc.trim()).then(() => { setCreating(false); setPicker(false); setName(""); setDesc(""); }, (x) => setErr((x as Error).message));
              }}>
                <label>Name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Japanese Study" /></label>
                <label>What it's for<input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Helps Oni file messages here" /></label>
                {err && <p role="alert">{err}</p>}
                <div className="gate-actions"><button type="submit" className="button-primary">Create Space</button><button type="button" className="button-quiet" onClick={() => setCreating(false)}>Cancel</button></div>
              </form>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Tab({ id, label, active, running, queued, tainted, pinned, onSelect, onClose, onPin }: {
  id: string; label: string; active: boolean; running: boolean; queued: number; tainted: boolean; pinned?: boolean;
  onSelect: (id: string) => void; onClose?: () => void; onPin?: () => void;
}) {
  return (
    <div className="space-tab" data-testid={`tab-${id}`} data-active={active || undefined}>
      <button type="button" role="tab" aria-selected={active} onClick={() => onSelect(id)}>
        {running && <i className="live-dot" role="img" aria-label="working" />}
        <span>{label}</span>
        {queued > 0 && <small title={`${queued} waiting`}>+{queued}</small>}
        {tainted && <TriangleAlert aria-label="being careful" className="text-caution" />}
      </button>
      {active && onPin && <button type="button" className="space-tab-act" onClick={onPin} aria-label={pinned ? "Unpin" : "Pin"} title={pinned ? "Unpin" : "Keep this tab open"}>{pinned ? <PinOff aria-hidden /> : <Pin aria-hidden />}</button>}
      {active && onClose && <button type="button" className="space-tab-act" onClick={onClose} aria-label={`Close ${label}`} title="Close this tab"><X aria-hidden /></button>}
    </div>
  );
}
