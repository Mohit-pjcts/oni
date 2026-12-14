import { Maximize2, Minimize2 } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

const KEY = "oni-split";
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export type PaneId = "a" | "b" | "c";
const Ctl = createContext<{ max: PaneId | null; toggle: (p: PaneId) => void }>({ max: null, toggle: () => undefined });
/** Lets a pane ask to fill the whole split area (and back). Escape also restores. */
export function usePane(id: PaneId): { maximized: boolean; toggle: () => void } {
  const c = useContext(Ctl);
  return { maximized: c.max === id, toggle: () => c.toggle(id) };
}

function load(): { col: number; row: number } {
  try { const v = JSON.parse(localStorage.getItem(KEY) ?? ""); return { col: clamp(+v.col, 0.25, 0.75), row: clamp(+v.row, 0.2, 0.7) }; } catch { return { col: 0.5, row: 0.45 }; }
}

/** A | (B over C). Both dividers drag, the sizes are remembered, and any pane can be maximized. */
export function SplitView({ a, b, c }: { a: ReactNode; b: ReactNode; c: ReactNode }) {
  const [frac, setFrac] = useState(load);
  const [dragging, setDragging] = useState<"col" | "row" | null>(null);
  const [max, setMax] = useState<PaneId | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const right = useRef<HTMLDivElement>(null);
  const ctl = useMemo(() => ({ max, toggle: (p: PaneId) => setMax((m) => (m === p ? null : p)) }), [max]);

  useEffect(() => {
    if (!max) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMax(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [max]);

  const drag = useCallback((which: "col" | "row") => (e: React.PointerEvent) => {
    e.preventDefault();
    const el = (which === "col" ? box : right).current!;
    const move = (ev: PointerEvent) => {
      const r = el.getBoundingClientRect();
      setFrac((f) => ({ ...f, [which]: which === "col" ? clamp((ev.clientX - r.left) / r.width, 0.25, 0.75) : clamp((ev.clientY - r.top) / r.height, 0.2, 0.7) }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); setDragging(null);
      setFrac((f) => { try { localStorage.setItem(KEY, JSON.stringify(f)); } catch { /* not persisted */ } return f; });
    };
    setDragging(which);
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
  }, []);

  // Hidden panes stay mounted (their graphs keep their state); they are just not displayed.
  const hide = (p: PaneId) => (max && max !== p ? { display: "none" } : {});
  const rightHidden = max === "a";
  return (
    <Ctl.Provider value={ctl}>
      <div ref={box} className="relative z-10 flex h-full w-full p-4" data-testid="split-view">
        <section style={{ width: max === "a" ? "100%" : `${frac.col * 100}%`, ...hide("a") }} className="glass-panel min-w-0 animate-in fade-in slide-in-from-left-2 duration-500" aria-label="Vault graph">{a}</section>
        {!max && <div role="separator" aria-orientation="vertical" aria-label="Resize panes" className={`split-divider w-4 cursor-col-resize ${dragging === "col" ? "on" : ""}`} onPointerDown={drag("col")} />}
        <div ref={right} style={rightHidden ? { display: "none" } : undefined} className="flex min-w-0 flex-1 flex-col">
          <section style={{ height: max === "b" ? "100%" : `${frac.row * 100}%`, ...hide("b") }} className="glass-panel min-h-0 animate-in fade-in slide-in-from-top-2 duration-500" aria-label="Agent graph">{b}</section>
          {!max && <div role="separator" aria-orientation="horizontal" aria-label="Resize panes" className={`split-divider h-4 cursor-row-resize ${dragging === "row" ? "on" : ""}`} onPointerDown={drag("row")} />}
          <section style={hide("c")} className="glass-panel min-h-0 flex-1 animate-in fade-in slide-in-from-bottom-2 duration-500" aria-label="Chat">
            <button type="button" aria-label={max === "c" ? "Restore Stream" : "Maximize Stream"}
                    className="absolute right-1 top-1 z-20 rounded p-1 text-paper/70 hover:text-paper" onClick={() => ctl.toggle("c")}>
              {max === "c" ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
            </button>
            {c}
          </section>
        </div>
      </div>
    </Ctl.Provider>
  );
}
