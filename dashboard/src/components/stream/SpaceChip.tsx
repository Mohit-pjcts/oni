// The Space chip: shows where a message was filed; click to move it (or to pin where the next message goes).
import { createContext, useContext, useEffect, useRef, useState } from "react";
import { Lock } from "lucide-react";
import { NO_SPACE, type SpaceInfo } from "@/lib/stream";
import { cn } from "@/lib/utils";

export const SpacesContext = createContext<SpaceInfo[]>([]);
export const AUTO = "__auto__";

export const spaceLabel = (id: string | null | undefined) => (!id || id === NO_SPACE ? "no space" : id);

/** A small hash-picked hue per Space, so the same Space always has the same colour. */
export function spaceHue(id: string): number {
  let h = 0;
  for (const c of id) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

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
  const hue = !auto && value && value !== NO_SPACE ? spaceHue(value) : null;
  const option = (id: string, label: string, selected: boolean) => (
    <button key={id} type="button" role="option" aria-selected={selected}
            onClick={() => { setOpen(false); if (!selected) onChange(id); }}
            className={cn("block w-full truncate rounded px-2 py-1 text-left font-mono text-[0.72rem] hover:bg-graphite/20", selected && "text-accent-signal")}>
      {label}
    </button>
  );
  return (
    <div ref={box} className="relative">
      <button
        type="button" disabled={locked} onClick={() => setOpen((o) => !o)} data-testid="space-chip" aria-haspopup="listbox"
        title={locked ? "Running: stop it, then send again to change its Space" : title ?? "Change the Space"}
        className={cn("inline-flex max-w-[11rem] items-center gap-1 truncate rounded-full border px-2 py-[1px] font-mono text-[0.64rem]",
                      locked ? "cursor-not-allowed opacity-70" : "hover:brightness-125")}
        style={hue !== null ? { borderColor: `hsl(${hue} 60% 55% / 0.6)`, color: `hsl(${hue} 70% 72%)` } : { borderColor: "rgb(120 120 140 / 0.5)", color: "rgb(160 160 180)" }}
      >
        {locked && <Lock className="size-2.5" />}
        {auto ? "auto" : spaceLabel(value)}
      </button>
      {open && (
        <div role="listbox" className="absolute bottom-full right-0 z-40 mb-1 max-h-72 w-56 overflow-y-auto rounded-lg border border-graphite/40 bg-card/95 p-1 shadow-xl backdrop-blur">
          {allowAuto && option(AUTO, "auto: Oni decides", auto)}
          {option(NO_SPACE, spaceLabel(NO_SPACE), !auto && value === NO_SPACE)}
          {active.map((s) => option(s.id, s.id, !auto && s.id === value))}
        </div>
      )}
    </div>
  );
}
