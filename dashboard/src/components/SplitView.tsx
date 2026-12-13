import { useCallback, useRef, useState, type ReactNode } from "react";

const KEY = "oni-split";
const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

function load(): { col: number; row: number } {
  try { const v = JSON.parse(localStorage.getItem(KEY) ?? ""); return { col: clamp(+v.col, 0.25, 0.75), row: clamp(+v.row, 0.2, 0.7) }; } catch { return { col: 0.5, row: 0.45 }; }
}

/** A | (B over C). Both dividers drag, and the sizes are remembered. */
export function SplitView({ a, b, c }: { a: ReactNode; b: ReactNode; c: ReactNode }) {
  const [frac, setFrac] = useState(load);
  const [dragging, setDragging] = useState<"col" | "row" | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const right = useRef<HTMLDivElement>(null);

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

  return (
    <div ref={box} className="relative z-10 flex h-full w-full p-3" data-testid="split-view">
      <section style={{ width: `${frac.col * 100}%` }} className="glass-panel min-w-0 animate-in fade-in slide-in-from-left-2 duration-500" aria-label="Vault graph">{a}</section>
      <div role="separator" aria-orientation="vertical" aria-label="Resize panes" className={`split-divider w-3 cursor-col-resize ${dragging === "col" ? "on" : ""}`} onPointerDown={drag("col")} />
      <div ref={right} className="flex min-w-0 flex-1 flex-col">
        <section style={{ height: `${frac.row * 100}%` }} className="glass-panel min-h-0 animate-in fade-in slide-in-from-top-2 duration-500" aria-label="Agent graph">{b}</section>
        <div role="separator" aria-orientation="horizontal" aria-label="Resize panes" className={`split-divider h-3 cursor-row-resize ${dragging === "row" ? "on" : ""}`} onPointerDown={drag("row")} />
        <section className="glass-panel min-h-0 flex-1 animate-in fade-in slide-in-from-bottom-2 duration-500" aria-label="Chat">{c}</section>
      </div>
    </div>
  );
}
