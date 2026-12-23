import { useState } from "react";
import { createPortal } from "react-dom";
import {
  AudioLines, Bell, Boxes, CalendarDays, CalendarClock, Cloud, CodeXml, FolderOpen, Globe,
  History, Library, Mail, Monitor, PanelsTopLeft, Smartphone, SquareKanban, SquareTerminal, type LucideIcon,
} from "lucide-react";
import { Dialog } from "@/components/ui/Dialog";
import type { AgentGraphData } from "@/api";

const icons: Record<string, LucideIcon> = {
  builtin: SquareTerminal, vault: Library, conversation: History, misc: Bell, codex: CodeXml,
  elevenlabs: AudioLines, runpod: Cloud, mac: PanelsTopLeft, google: Mail, board: SquareKanban,
  schedule: CalendarDays, task: CalendarClock, stage: Monitor, phone: Smartphone, runpod_volume: FolderOpen, researcher: Globe,
};

export interface Port {
  host: HTMLElement;
  id: string;
  label: string;
  group: string;
  tools: AgentGraphData["nodes"];
}

export function Ports({ ports }: { ports: Port[] }) {
  const [selected, choose] = useState<string>();
  const active = ports.find((p) => p.id === selected);
  return <>
    {ports.map(({ host, label, group, id }) => {
      const Icon = icons[group] ?? Boxes;
      return createPortal(
        <button type="button" title={label} aria-label={`Explore ${label}`} aria-haspopup="dialog" onClick={() => choose(id)}>
          <span><Icon aria-hidden /></span><span className="map-caption">{label}</span>
        </button>, host, id);
    })}
    {active && <Dialog title={active.label} onClose={() => choose(undefined)} width="32rem">
      <ul className="atlas-tools">{active.tools.map((t) => (
        <li key={t.id}><strong>{t.label.replace(/_/g, " ")}</strong>{t.doc && <p>{t.doc}</p>}</li>
      ))}</ul>
    </Dialog>}
  </>;
}
