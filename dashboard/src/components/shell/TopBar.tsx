// The one bar across the top: where you can go, in words, and how much of Claude is used. When the window is too narrow for all
// of it, the usage line shortens first, then the last four places fold behind "More". Nothing shrinks.
import { BookOpen, ChevronDown, Command, Map as MapIcon } from "lucide-react";
import type { Health } from "@/api";
import { IconButton } from "@/components/ui/Button";
import { Menu } from "@/components/ui/Menu";
import { PLACES, PRIMARY, REST, type Tab } from "@/lib/places";
import { ThemeButton } from "./ThemeButton";
import { Usage } from "./Usage";

export function TopBar({ tab, onChange, health, reading, onReading, onMap, onPalette, waiting, onWaiting }: {
  tab: Tab; onChange: (t: Tab) => void; health: Health | null; reading: boolean; onReading: () => void; onMap: () => void; onPalette: () => void; waiting: number; onWaiting: () => void;
}) {
  const folded = REST.find((p) => p.value === tab);
  return (
    <header className="topbar">
      <span className="wordmark">
        <svg viewBox="0 0 36 36" aria-hidden="true" fill="none" stroke="currentColor">
          <path d="M4 15C5 8 14 2 21 3S35 13 32 21 21 34 13 32 1 24 4 15Z" />
          <path d="M9 16C11 10 16 7 21 8S29 15 27 20 20 29 14 27 7 22 9 16Z" />
          <circle cx="18" cy="18" r="4" fill="currentColor" stroke="none" />
        </svg>Oni
      </span>
      <nav aria-label="Places" className="topbar-places">
        {PLACES.map((p, i) => (
          <button key={p.value} type="button" className="place" data-rest={i >= PRIMARY.length || undefined} aria-current={tab === p.value ? "page" : undefined} data-testid={`nav-rail-${p.value}`} onClick={() => onChange(p.value)}>{p.label}</button>
        ))}
        <span className="topbar-more">
          <Menu label="More places" items={REST.map((p) => ({ key: p.value, label: p.label, icon: <p.icon aria-hidden />, selected: tab === p.value, onSelect: () => onChange(p.value) }))}
                trigger={(t) => <button type="button" className="place" aria-current={folded ? "page" : undefined} aria-label={folded && `${folded.label}, more places`} {...t}>{folded?.label ?? "More"}<ChevronDown aria-hidden /></button>} />
        </span>
      </nav>
      <div className="topbar-end">
        {waiting > 0 && <button type="button" className="waiting" onClick={onWaiting} data-testid="waiting"><span className="waiting-long">{waiting === 1 ? "Oni is asking" : `Oni is asking ${waiting} things`}</span><span className="waiting-short">{waiting} to answer</span></button>}
        <Usage health={health} onOpen={() => onChange("cost")} />
        <IconButton label="Find a place or command" keys="⌘K" onClick={onPalette}><Command aria-hidden /></IconButton>
        {tab === "chat" && <span className="topbar-map"><IconButton label="Open or close the map" onClick={onMap}><MapIcon aria-hidden /></IconButton></span>}
        {tab === "chat" && <IconButton label={reading ? "Leave reading mode" : "Reading mode: only the conversation"} keys="R" aria-pressed={reading} onClick={onReading}><BookOpen aria-hidden /></IconButton>}
        <span className="topbar-theme"><ThemeButton /></span>
      </div>
    </header>
  );
}
