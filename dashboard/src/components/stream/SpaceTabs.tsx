// The filters above the conversation: All, plus a tab for each Space that is busy, or was used or opened in the last hour (they open themselves)
// and pinned ones. A tab is a filtered view of the one Stream. Tabs that do not fit fold into the menu at the end of the row.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Archive, ChevronDown, FolderOpen, Pin, PinOff, Plus, TriangleAlert, X } from "lucide-react";
import { IconButton } from "@/components/ui/Button";
import { Menu, type MenuItem } from "@/components/ui/Menu";
import { chatBus } from "@/lib/chatBus";
import { recall, remember } from "@/lib/remember";
import { NO_SPACE, type SpaceInfo, type SpaceState } from "@/lib/stream";
import { spaceLabel } from "./SpaceChip";
import { SpacesDialog } from "./SpacesDialog";

const KEY = "oni-space-tabs";
const HOUR = 3600;

interface Saved { pinned: string[]; closed: Record<string, number>; opened: Record<string, number> }
function load(): Saved {
  const v = recall<Partial<Saved>>(KEY, {});
  return { pinned: Array.isArray(v?.pinned) ? v.pinned : [], closed: v?.closed ?? {}, opened: v?.opened ?? {} };
}

export interface TabSpace { id: string; running: boolean; queued: number; tainted: string[]; last_at: number | null; status: string }

/** Which Space tabs are open: pinned, or active (running, queued, used or looked at in the last hour) unless closed since. */
export function openTabs(all: TabSpace[], saved: Saved, now: number): string[] {
  const out: string[] = [];
  for (const s of all) {
    if (s.status === "archived") continue;
    const pinned = saved.pinned.includes(s.id);
    const used = Math.max(s.last_at ?? 0, saved.opened[s.id] ?? 0), recent = now - used < HOUR;
    const busy = s.running || s.queued > 0;
    const closedAt = saved.closed[s.id];
    const reopened = closedAt === undefined || used > closedAt;  // used or opened again since it was closed
    if (pinned || ((busy || recent) && reopened)) out.push(s.id);
  }
  return out;
}

/** How many of these widths fit in a row, leaving room for the fold button unless everything fits. */
export function howManyFit(widths: number[], room: number, gap: number, fold: number): number {
  let used = 0;
  const total = widths.reduce((sum, w) => sum + w + gap, 0) - gap;
  if (total <= room) return widths.length;
  for (let i = 0; i < widths.length; i++) { used += widths[i] + gap; if (used > room - fold) return i; }
  return widths.length;
}

export function SpaceTabs({ spaces, none, active, onSelect, onCreate, onArchive, onRefresh }: {
  spaces: SpaceInfo[]; none: SpaceState | null; active: string; onSelect: (tab: string) => void;
  onRefresh: () => Promise<void> | void; onCreate: (name: string, description: string) => Promise<void>; onArchive: (id: string) => Promise<void> | void;
}) {
  const [saved, setSaved] = useState<Saved>(load);
  const [dialog, setDialog] = useState(false);
  const row = useRef<HTMLDivElement>(null);
  const save = (s: Saved) => { setSaved(s); remember(KEY, s); };
  useEffect(() => chatBus.on((c) => { if (c.do === "spaces") setDialog(true); }), []);

  const all: TabSpace[] = useMemo(() => [
    ...spaces.map((s) => ({ id: s.id, running: s.running, queued: s.queued, tainted: s.tainted, last_at: s.last_at, status: s.status })),
    ...(none ? [{ id: NO_SPACE, running: none.running, queued: none.queued, tainted: none.tainted, last_at: none.last_at, status: "active" }] : []),
  ], [spaces, none]);
  const byId = useMemo(() => new Map(all.map((s) => [s.id, s])), [all]);
  const open = openTabs(all, saved, Date.now() / 1000);
  if (active !== "all" && byId.has(active) && !open.includes(active)) open.push(active);

  // Looking at a Space counts as using it, however you got there: its tab must not vanish when you go back to All.
  useEffect(() => {
    if (active === "all") return;
    setSaved((was) => { const next = { ...was, opened: { ...was.opened, [active]: Date.now() / 1000 } }; remember(KEY, next); return next; });
  }, [active]);

  // The row is measured, not guessed: a Space's name can be any length.
  const [fit, setFit] = useState(99);
  const measure = useCallback(() => {
    const el = row.current;
    if (!el) return;
    const widths = [...el.querySelectorAll<HTMLElement>("[data-ghost]")].map((g) => g.offsetWidth);
    setFit(howManyFit(widths, el.clientWidth, parseFloat(getComputedStyle(el).columnGap) || 0, 88));
  }, []);
  useLayoutEffect(measure);
  useEffect(() => { if (!row.current || typeof ResizeObserver === "undefined") return; const ro = new ResizeObserver(measure); ro.observe(row.current); void document.fonts?.ready.then(measure); return () => ro.disconnect(); }, [measure]);
  // "All" always shows, and so does the Space you are in.
  const room = Math.max(0, fit - 1), at = open.indexOf(active);
  const shown = at >= room && room > 0 ? [...open.slice(0, room - 1), active] : at >= 0 && room === 0 ? [active] : open.slice(0, room), folded = open.filter((id) => !shown.includes(id));

  const close = (id: string) => { save({ ...saved, pinned: saved.pinned.filter((p) => p !== id), closed: { ...saved.closed, [id]: Date.now() / 1000 } }); if (active === id) onSelect("all"); };
  const togglePin = (id: string) => save({ ...saved, pinned: saved.pinned.includes(id) ? saved.pinned.filter((p) => p !== id) : [...saved.pinned, id] });
  const arrows = (e: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const tabs = ["all", ...shown], next = tabs[(tabs.indexOf(active) + step + tabs.length) % tabs.length];
    e.preventDefault(); onSelect(next);
    requestAnimationFrame(() => row.current?.querySelector<HTMLElement>("[aria-selected=true]")?.focus());
  };
  const options = (id: string): MenuItem[] => [
    { key: "pin", label: saved.pinned.includes(id) ? "Stop keeping this tab" : "Keep this tab open", icon: saved.pinned.includes(id) ? <PinOff aria-hidden /> : <Pin aria-hidden />, onSelect: () => togglePin(id) },
    { key: "close", label: "Close this tab", icon: <X aria-hidden />, onSelect: () => close(id) },
    ...(id === NO_SPACE ? [] : [{ key: "archive", label: "Archive this Space", icon: <Archive aria-hidden />, ruleAbove: true, onSelect: () => void onArchive(id) }]),
  ];
  const tab = (id: string) => { const s = byId.get(id)!; return { id, label: spaceLabel(id), running: s.running, queued: s.queued, tainted: s.tainted.length > 0 }; };
  const everything = { id: "all", label: "All", running: all.some((s) => s.running), queued: 0, tainted: false };

  return (
    <div className="space-tabs" data-testid="space-tabs">
      <div ref={row} className="space-tabs-row">
        {/* The arrows only move between tabs that are themselves buttons. */}
        <div role="tablist" tabIndex={-1} aria-label="Show messages from" className="contents" onKeyDown={arrows}>
          {[everything, ...shown.map(tab)].map((t) => <Tab key={t.id} {...t} active={active === t.id} onSelect={onSelect} />)}
        </div>
        {active !== "all" && byId.has(active) && (
          <Menu label={`${spaceLabel(active)} options`} items={options(active)} trigger={(t) => <button type="button" className="tab-options" aria-label={`${spaceLabel(active)} options`} title="Keep, close or archive" {...t}><ChevronDown aria-hidden /></button>} />
        )}
        {folded.length > 0 && (
          <Menu label="More Spaces" items={folded.map((id) => { const t = tab(id); return { key: id, label: `${t.label}${t.running ? ", working" : ""}${t.tainted ? ", email permissions suspended" : ""}`, icon: <FolderOpen aria-hidden />, onSelect: () => onSelect(id) }; })}
                trigger={(t) => <button type="button" className="tab" data-testid="more-spaces" {...t}>{folded.some((id) => byId.get(id)?.running) && <i className="live-dot" />}<span>{folded.length} more</span></button>} />
        )}
        <div className="tab-ghosts" aria-hidden>{[everything, ...open.map(tab)].map((t) => <span key={t.id} data-ghost className="tab"><TabFace {...t} /></span>)}</div>
      </div>
      <IconButton label="Spaces: open, create or archive" keys="S" onClick={() => setDialog(true)} data-testid="open-spaces"><Plus aria-hidden /></IconButton>
      {dialog && <SpacesDialog all={all} onOpen={onSelect} onCreate={onCreate} onArchive={onArchive} onRefresh={onRefresh} onClose={() => setDialog(false)} />}
    </div>
  );
}

interface Face { id: string; label: string; running: boolean; queued: number; tainted: boolean }
function TabFace({ label, running, queued, tainted }: Face) {
  return <>
    {running && <i className="live-dot" role="img" aria-label="working" />}
    <span>{label}</span>
    {queued > 0 && <small title={`${queued} waiting`}>+{queued}</small>}
    {tainted && <TriangleAlert aria-label="email permissions suspended" className="text-caution" />}
  </>;
}

function Tab({ active, onSelect, ...face }: Face & { active: boolean; onSelect: (id: string) => void }) {
  return (
    <span data-testid={`tab-${face.id}`} className="contents">
      <button type="button" role="tab" className="tab" aria-selected={active} tabIndex={active ? 0 : -1} aria-controls="transcript" onClick={() => onSelect(face.id)}><TabFace {...face} /></button>
    </span>
  );
}
