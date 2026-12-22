// The Space chip: shows where a message was filed; click to move it (or to pin where the next message goes).
import { createContext, useContext, useEffect, useRef, useState } from "react";
import { Check, ChevronDown } from "lucide-react";
import { NO_SPACE, type SpaceInfo } from "@/lib/stream";

export const SpacesContext = createContext<SpaceInfo[]>([]);
export const AUTO = "__auto__";

export const spaceLabel = (id: string | null | undefined) => (!id || id === NO_SPACE ? "No Space" : id);

export function SpaceChip({ value, onChange, locked = false, auto = false, allowAuto = false, title }: {
  value: string | null; onChange: (space: string) => void; locked?: boolean; auto?: boolean; allowAuto?: boolean; title?: string;
}) {
  const spaces = useContext(SpacesContext);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);

  const active = spaces.filter((s) => s.status === "active");
  const option = (id: string, label: string, selected: boolean) => (
    <button key={id} type="button" role="option" aria-selected={selected} onClick={() => { setOpen(false); if (!selected) onChange(id); }}>
      <span>{label}</span>{selected && <Check aria-hidden />}
    </button>
  );
  return (
    <div ref={box} className="space-chip" onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <button
        type="button" disabled={locked} onClick={() => setOpen((o) => !o)} data-testid="space-chip" aria-haspopup="listbox" aria-expanded={open}
        title={locked ? "Running: stop it, then send again to change its Space" : title ?? "Move this to another Space"}
      >
        <span>{auto ? "Oni picks the Space" : spaceLabel(value)}</span>{!locked && <ChevronDown aria-hidden />}
      </button>
      {open && (
        <div role="listbox" aria-label="Space" className="menu" data-up={allowAuto || undefined}>
          {allowAuto && option(AUTO, "Oni picks the Space", auto)}
          {option(NO_SPACE, spaceLabel(NO_SPACE), !auto && value === NO_SPACE)}
          {active.map((s) => option(s.id, s.id, !auto && s.id === value))}
        </div>
      )}
    </div>
  );
}
