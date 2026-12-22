// The places in the bar, in the order their number keys follow. The address keeps the open one, so a reload, a link and the
// browser's Back button all work.
import { useCallback, useEffect, useState } from "react";
import { BellRing, CalendarDays, Gauge, Images, MessageCircle, NotebookPen, Repeat, SquareKanban, type LucideIcon } from "lucide-react";

export type Tab = "chat" | "calendar" | "board" | "journal" | "background" | "automations" | "media" | "cost";
export interface Place { value: Tab; label: string; icon: LucideIcon }

export const PLACES: Place[] = [
  { value: "chat", label: "Chat", icon: MessageCircle }, { value: "calendar", label: "Calendar", icon: CalendarDays },
  { value: "board", label: "Board", icon: SquareKanban }, { value: "journal", label: "Journal", icon: NotebookPen },
  { value: "background", label: "Brief & alerts", icon: BellRing }, { value: "automations", label: "Automations", icon: Repeat },
  { value: "media", label: "Media", icon: Images }, { value: "cost", label: "Cost", icon: Gauge },
];
/** The ones that stay in reach when there is no room for all: the phone's bottom bar, and a narrow window. */
export const PRIMARY = PLACES.slice(0, 4), REST = PLACES.slice(4);

const read = (): Tab => { const h = window.location.hash.slice(1); return PLACES.some((p) => p.value === h) ? (h as Tab) : "chat"; };

export function usePlace(): [Tab, (t: Tab) => void] {
  const [tab, setTab] = useState<Tab>(read);
  useEffect(() => { const f = () => setTab(read()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  const go = useCallback((t: Tab) => { if (t !== read()) window.location.hash = t === "chat" ? "" : t; setTab(t); }, []);
  return [tab, go];
}
