// Moving a card with the mouse. Where it will land is worked out from the cards as they are on the screen now.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { BoardColumnId, BoardTask } from "@/lib/api";

/** Where a card will land: a column, and its place among the cards already there (without the dragged one). */
export interface DropTarget { column: BoardColumnId; index: number }
export interface Drag { id: string; width: number; height: number; x: number; y: number; target: DropTarget | null }

const THRESHOLD = 5;  // pixels before a press becomes a drag, so a click stays a click

/** The task put in its new place, in the one list all columns share. */
export function place(items: BoardTask[], id: string, target: DropTarget): BoardTask[] {
  const moved = items.find((t) => t.id === id);
  if (!moved) return items;
  const rest = items.filter((t) => t.id !== id), anchor = rest.filter((t) => t.column === target.column)[target.index];
  const at = anchor ? rest.indexOf(anchor) : rest.length;
  return [...rest.slice(0, at), { ...moved, column: target.column }, ...rest.slice(at)];
}

export function useBoardDrag() {
  const [drag, setDrag] = useState<Drag | null>(null);
  const teardown = useRef<(() => void) | null>(null);
  useEffect(() => () => teardown.current?.(), []);

  const targetAt = (x: number, y: number, id: string): DropTarget | null => {
    for (const col of document.querySelectorAll<HTMLElement>("[data-column]")) {
      const r = col.getBoundingClientRect();
      if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue;
      const cards = [...col.querySelectorAll<HTMLElement>("[data-task]")].filter((c) => c.dataset.task !== id);
      const index = cards.findIndex((c) => { const b = c.getBoundingClientRect(); return y < b.top + b.height / 2; });
      return { column: col.dataset.column as BoardColumnId, index: index < 0 ? cards.length : index };
    }
    return null;
  };

  const start = (e: ReactPointerEvent<HTMLElement>, id: string, onDrop: (id: string, target: DropTarget) => void) => {
    // A finger scrolls; its way to move a card is the card's menu.
    if (e.button !== 0 || e.pointerType === "touch" || (e.target as HTMLElement).closest("button, [role=menu]")) return;
    const r = e.currentTarget.getBoundingClientRect(), from = { x: e.clientX, y: e.clientY }, offset = { x: from.x - r.left, y: from.y - r.top };
    let started = false, target: DropTarget | null = null;
    const move = (ev: PointerEvent) => {
      if (!started && Math.abs(ev.clientX - from.x) + Math.abs(ev.clientY - from.y) < THRESHOLD) return;
      if (!started) { started = true; document.body.style.userSelect = "none"; }
      target = targetAt(ev.clientX, ev.clientY, id);
      setDrag({ id, width: r.width, height: r.height, x: ev.clientX - offset.x, y: ev.clientY - offset.y, target });
    };
    const end = () => { teardown.current?.(); setDrag(null); };
    const up = () => { end(); if (started && target) onDrop(id, target); };
    const key = (ev: KeyboardEvent) => { if (ev.key === "Escape") end(); };
    teardown.current = () => {
      document.body.style.userSelect = "";
      window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", end); window.removeEventListener("keydown", key);
      teardown.current = null;
    };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", end); window.addEventListener("keydown", key);
  };
  return { drag, start };
}
