import { useState } from "react";
import { createPortal } from "react-dom";
import { Illustration } from "@/components/ui/Illustration";
import { Dialog } from "@/components/ui/Dialog";
import type { AgentGraphData } from "@/api";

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
      return createPortal(
        <button type="button" title={label} aria-label={`Explore ${label}`} aria-haspopup="dialog" onClick={() => choose(id)}>
          <span><Illustration name={group} /></span><span className="map-caption">{label}</span>
        </button>, host, id);
    })}
    {active && <Dialog title={active.label} onClose={() => choose(undefined)} width="32rem">
      <ul className="atlas-tools">{active.tools.map((t) => (
        <li key={t.id}><strong>{t.label.replace(/_/g, " ")}</strong>{t.doc && <p>{t.doc}</p>}</li>
      ))}</ul>
    </Dialog>}
  </>;
}
