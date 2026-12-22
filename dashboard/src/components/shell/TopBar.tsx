// The app's one bar: where you can go, in words, and how much of the Claude subscription is used. It lies on the map.
import { useEffect, useRef, useState } from "react";
import { Menu, Monitor, Moon, Sun, X } from "lucide-react";
import type { Health } from "@/api";
import { useTheme, type Theme } from "@/lib/theme";

export type Tab = "chat" | "journal" | "cost" | "board" | "calendar" | "automations" | "background" | "media";

const PLACES: { value: Tab; label: string }[] = [
  { value: "chat", label: "Chat" }, { value: "calendar", label: "Calendar" }, { value: "board", label: "Board" }, { value: "journal", label: "Journal" },
  { value: "background", label: "Brief & alerts" }, { value: "automations", label: "Automations" }, { value: "media", label: "Media" }, { value: "cost", label: "Cost" },
];
const NEXT: Record<Theme, Theme> = { system: "light", light: "dark", dark: "system" };
const THEME = { system: { icon: Monitor, label: "Matches your Mac" }, light: { icon: Sun, label: "Light" }, dark: { icon: Moon, label: "Dark" } } as const;
const pct = (n: number) => `${Math.round(n * 100)}%`;

function Usage({ health }: { health: Health | null }) {
  const u = health?.usage;
  if (!u || u.five_hour == null) return null;
  const hot = u.five_hour >= 0.7;
  return (
    <span className="usage-line" data-hot={hot || undefined} title={hot ? "Background jobs wait while the 5-hour window is above 70%" : "How much of your Claude subscription is used"}>
      <b>{pct(u.five_hour)}</b> of 5 hours{u.seven_day != null && <>, <b>{pct(u.seven_day)}</b> of the week</>}
    </span>
  );
}

function ThemeButton() {
  const { theme, setTheme } = useTheme();
  const { icon: Icon, label } = THEME[theme];
  return <button type="button" className="icon-button" onClick={() => setTheme(NEXT[theme])} aria-label={`Theme: ${label}. Change it`} title={`Theme: ${label}`}><Icon aria-hidden /></button>;
}

export function TopBar({ tab, onChange, health }: { tab: Tab; onChange: (t: Tab) => void; health: Health | null }) {
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => { if (e instanceof KeyboardEvent ? e.key === "Escape" : !menu.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", close); window.addEventListener("keydown", close);
    return () => { window.removeEventListener("mousedown", close); window.removeEventListener("keydown", close); };
  }, [open]);
  const links = (test: boolean) => PLACES.map((p) => (
    <button key={p.value} type="button" aria-current={tab === p.value ? "page" : undefined} data-testid={test ? `nav-rail-${p.value}` : undefined} onClick={() => { setOpen(false); onChange(p.value); }}>{p.label}</button>
  ));
  return (
    <header className="topbar" data-map={tab === "chat" || undefined}>
      <span className="wordmark">Oni</span>
      <nav aria-label="Views" className="topbar-places">{links(true)}</nav>
      <div className="topbar-end">
        <Usage health={health} />
        <span className="topbar-theme"><ThemeButton /></span>
        <div ref={menu} className="topbar-menu">
          <button type="button" className="icon-button" aria-label={open ? "Close menu" : "Menu"} aria-expanded={open} onClick={() => setOpen((o) => !o)}>{open ? <X aria-hidden /> : <Menu aria-hidden />}</button>
          {open && <div className="topbar-sheet"><nav aria-label="Views">{links(false)}</nav><div className="topbar-sheet-end"><Usage health={health} /><ThemeButton /></div></div>}
        </div>
      </div>
    </header>
  );
}
