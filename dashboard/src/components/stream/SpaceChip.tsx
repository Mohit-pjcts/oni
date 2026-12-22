// The Space chip: shows where a message was filed; click to move it (or to pin where the next message goes).
import { createContext, useContext } from "react";
import { ChevronDown } from "lucide-react";
import { Menu } from "@/components/ui/Menu";
import { NO_SPACE, type SpaceInfo } from "@/lib/stream";

export const SpacesContext = createContext<SpaceInfo[]>([]);
export const AUTO = "__auto__";

export const spaceLabel = (id: string | null | undefined) => (!id || id === NO_SPACE ? "No Space" : id);

export function SpaceChip({ value, onChange, locked = false, auto = false, allowAuto = false }: {
  value: string | null; onChange: (space: string) => void; locked?: boolean; auto?: boolean; allowAuto?: boolean;
}) {
  const spaces = useContext(SpacesContext);
  const option = (id: string, label: string, selected: boolean) => ({ key: id, label, selected, onSelect: () => { if (!selected) onChange(id); } });
  const items = [
    ...(allowAuto ? [option(AUTO, "Oni picks the Space", auto)] : []),
    option(NO_SPACE, spaceLabel(NO_SPACE), !auto && value === NO_SPACE),
    ...spaces.filter((s) => s.status === "active").map((s) => option(s.id, s.id, !auto && s.id === value)),
  ];
  const name = auto ? "Oni picks the Space" : spaceLabel(value);
  return (
    <Menu label="Space" items={items} trigger={(t) => (
      <button type="button" className="space-chip" disabled={locked} data-testid="space-chip" {...t}
              aria-label={allowAuto ? `Where this message goes: ${name}` : `In ${name}. Move it`}
              title={locked ? "Running: stop it, then send again to change its Space" : allowAuto ? "Where this message goes" : "Move this to another Space"}>
        <span>{auto ? <>Oni picks<span className="wide-only"> the Space</span></> : name}</span>{!locked && <ChevronDown aria-hidden />}
      </button>
    )} />
  );
}
