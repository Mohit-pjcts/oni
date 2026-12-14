// Tabs above panel C: All, plus a tab for each Space that is busy or was used in the last hour (they open themselves),
// pinned ones, and a `+` picker for every Space. A tab is a filtered view of the one Stream.
import { useEffect, useMemo, useRef, useState } from "react";
import { SpaceSettings } from "./SpaceSettings";
import { BookOpen, Archive, Loader2, Pin, PinOff, Plus, ShieldAlert, X } from "lucide-react";
import { NO_SPACE, type SpaceInfo, type SpaceState } from "@/lib/stream";
import { cn } from "@/lib/utils";
import { spaceHue, spaceLabel } from "./SpaceChip";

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
    <div className="flex min-w-0 items-center gap-1 border-b border-graphite/30 px-2 pt-1.5" role="tablist" aria-label="Spaces" data-testid="space-tabs">
      <Tab id="all" label="All" active={active === "all"} running={anyBusy} queued={0} tainted={false} onSelect={onSelect} />
      <div className="flex min-w-0 items-center gap-1 overflow-x-auto">
        {tabs.map((id) => {
          const s = byId.get(id)!;
          return (
            <Tab key={id} id={id} label={spaceLabel(id)} active={active === id} running={s.running} queued={s.queued} tainted={s.tainted.length > 0}
                 pinned={saved.pinned.includes(id)} hue={id === NO_SPACE ? null : spaceHue(id)} onSelect={onSelect} onClose={() => close(id)} onPin={() => togglePin(id)} />
          );
        })}
      </div>
      <div ref={box} className="relative ml-auto shrink-0">
        <button type="button" onClick={() => setPicker((p) => !p)} aria-label="Open a Space" title="Open a Space" className="rounded p-1 text-muted-foreground hover:bg-graphite/20 hover:text-foreground">
          <Plus className="size-3.5" />
        </button>
        {picker && (
          <div className="absolute right-0 top-full z-40 mt-1 w-64 rounded-lg border border-graphite/40 bg-card/95 p-1 shadow-xl backdrop-blur" data-testid="space-picker">
            {!creating ? (
              <>
                <div className="max-h-72 overflow-y-auto">
                  {all.filter((s) => s.status !== "archived").map((s) => (
                    <div key={s.id} className="group flex items-center">
                      <button type="button" onClick={() => open(s.id)} className="min-w-0 flex-1 truncate rounded px-2 py-1 text-left font-mono text-[0.72rem] hover:bg-graphite/20">{spaceLabel(s.id)}</button>
                      <button aria-label={`Learned examples for ${spaceLabel(s.id)}`} onClick={() => setDetails(s.id)} className="p-1"><BookOpen className="size-3" /></button>
                      {s.id !== NO_SPACE && (
                        <button type="button" title={`Archive ${s.id}: out of routing and tabs; notes and files stay`} aria-label={`Archive ${s.id}`}
                                onClick={() => { onArchive(s.id); setPicker(false); }} className="rounded p-1 text-muted-foreground opacity-0 hover:text-foreground group-hover:opacity-100">
                          <Archive className="size-3" />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
                {all.some(s => s.status === "archived") && <details className="p-2 text-xs">
                  <summary>Archived Spaces</summary>
                  {all.filter(s => s.status === "archived").map(s => <button key={s.id} className="block py-1" onClick={() => setDetails(s.id)}>{s.id}</button>)}
                </details>}
                {details && <SpaceSettings key={details} id={details} archived={byId.get(details)?.status === "archived"} onChange={onRefresh} />}
                <button type="button" onClick={() => setCreating(true)} className="mt-1 w-full rounded border-t border-graphite/30 px-2 py-1.5 text-left font-mono text-[0.72rem] text-accent-signal hover:bg-graphite/20">+ new Space…</button>
              </>
            ) : (
              <form className="flex flex-col gap-1.5 p-1.5" onSubmit={(e) => {
                e.preventDefault();
                if (!name.trim()) return;
                setErr(null);
                onCreate(name.trim(), desc.trim()).then(() => { setCreating(false); setPicker(false); setName(""); setDesc(""); }, (x) => setErr((x as Error).message));
              }}>
                <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Name (e.g. Japanese Study)" className="rounded border border-graphite/40 bg-background/60 px-2 py-1 text-xs" />
                <input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="What it's for (helps Oni route)" className="rounded border border-graphite/40 bg-background/60 px-2 py-1 text-xs" />
                {err && <div className="text-[0.7rem] text-rust">{err}</div>}
                <div className="flex justify-end gap-1">
                  <button type="button" onClick={() => setCreating(false)} className="rounded px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground">Cancel</button>
                  <button type="submit" className="rounded bg-accent-signal px-2 py-0.5 text-xs text-white">Create</button>
                </div>
              </form>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Tab({ id, label, active, running, queued, tainted, pinned, hue = null, onSelect, onClose, onPin }: {
  id: string; label: string; active: boolean; running: boolean; queued: number; tainted: boolean; pinned?: boolean; hue?: number | null;
  onSelect: (id: string) => void; onClose?: () => void; onPin?: () => void;
}) {
  return (
    <div role="tab" aria-selected={active} data-testid={`tab-${id}`}
         className={cn("group flex shrink-0 items-center gap-1 rounded-t-md border border-b-0 px-2 py-1 font-mono text-[0.7rem]",
                       active ? "border-graphite/40 bg-card/60 text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
      <button type="button" onClick={() => onSelect(id)} className="flex items-center gap-1.5">
        {hue !== null && <span className="inline-block size-1.5 rounded-full" style={{ background: `hsl(${hue} 70% 65%)` }} />}
        <span className="max-w-[9rem] truncate">{label}</span>
        {running && <Loader2 className="size-3 animate-spin text-accent-signal" aria-label="running" />}
        {queued > 0 && <span className="rounded bg-graphite/30 px-1 text-[0.6rem]" title={`${queued} queued`}>{queued}</span>}
        {tainted && <ShieldAlert className="size-3 text-amber-400" aria-label="tainted" />}
      </button>
      {onPin && (
        <button type="button" onClick={onPin} aria-label={pinned ? "Unpin" : "Pin"} title={pinned ? "Unpin" : "Keep this tab open"}
                className={cn("rounded p-0.5 hover:text-foreground", pinned ? "text-accent-signal" : "opacity-0 group-hover:opacity-100")}>
          {pinned ? <Pin className="size-2.5" /> : <PinOff className="size-2.5" />}
        </button>
      )}
      {onClose && (
        <button type="button" onClick={onClose} aria-label={`Close ${label}`} className="rounded p-0.5 opacity-0 hover:text-foreground group-hover:opacity-100"><X className="size-2.5" /></button>
      )}
    </div>
  );
}
