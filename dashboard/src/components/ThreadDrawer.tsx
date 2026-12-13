import { Plus, X } from "lucide-react";
import { useState } from "react";
import type { Thread } from "../api";

/** The thread list as a slide-over (the split view needs the width): pick a thread, start a new chat, delete one. */
export function ThreadDrawer({ threads, active, onSelect, onNew, onDelete, onClose }: {
  threads: Thread[]; active: string | null; onSelect: (id: string) => void; onNew: () => void; onDelete: (id: string) => void; onClose: () => void;
}) {
  const [confirm, setConfirm] = useState<string | null>(null);  // two-step delete: no browser dialog
  return (
    <>
      <div className="fixed inset-0 z-30" onClick={onClose} aria-hidden />
      <aside className="glass-panel frosted fixed bottom-3 left-[60px] top-3 z-40 flex w-72 flex-col gap-2 p-3 animate-in fade-in slide-in-from-left-3 duration-200" aria-label="Threads">
        <div className="flex items-center justify-between">
          <span className="panel-label text-[0.7rem] text-white/70">THREADS</span>
          <button type="button" className="glass-chip" onClick={onNew}><Plus className="size-3.5" />new chat</button>
        </div>
        <ul className="-mr-1 flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto pr-1">
          {threads.map((t) => (
            <li key={t.id} className={`group flex items-center rounded-lg ${t.id === active ? "bg-white/12" : "hover:bg-white/8"}`}>
              <button type="button" className="min-w-0 flex-1 truncate px-2.5 py-1.5 text-left text-sm text-white/90" onClick={() => onSelect(t.id)}>
                {t.running && <span className="mr-1.5 inline-block size-1.5 animate-pulse rounded-full bg-accent-signal align-middle" title="running" />}
                {t.title}
              </button>
              {confirm === t.id
                ? <button type="button" className="mr-1 rounded-md bg-alarm/80 px-2 py-0.5 text-xs text-white" disabled={t.running} onClick={() => { setConfirm(null); onDelete(t.id); }}>delete?</button>
                : <button type="button" aria-label={`Delete ${t.title}`} disabled={t.running} className="mr-1 hidden rounded-md p-1 text-white/55 hover:text-white group-hover:block" onClick={() => setConfirm(t.id)}><X className="size-3.5" /></button>}
            </li>
          ))}
          {threads.length === 0 && <li className="px-2 py-3 text-sm text-white/55">No conversations yet.</li>}
        </ul>
      </aside>
    </>
  );
}
