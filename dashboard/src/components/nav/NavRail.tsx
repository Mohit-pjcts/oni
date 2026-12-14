import { BookOpen, CalendarClock, CalendarDays, DollarSign, History, Image, Kanban, MessageSquare, PanelLeft, SquarePen, Zap, type LucideIcon } from "lucide-react";
import { ThemeToggle } from "@/components/theme/ThemeToggle";
import { cn } from "@/lib/utils";

export type Tab = "chat" | "history" | "journal" | "cost" | "board" | "calendar" | "automations" | "background" | "media";

const NAV_ITEMS: { value: Tab; label: string; icon: LucideIcon }[] = [
  { value: "chat", label: "Chat", icon: MessageSquare },
  { value: "history", label: "History", icon: History },
  { value: "journal", label: "Journal", icon: BookOpen },
  { value: "cost", label: "Cost", icon: DollarSign },
  { value: "board", label: "Board", icon: Kanban },
  { value: "calendar", label: "Calendar", icon: CalendarDays },
  { value: "automations", label: "Automations", icon: Zap },
  { value: "background", label: "Brief & alerts", icon: CalendarClock },
  { value: "media", label: "Media", icon: Image },
];

function RailButton({ label, icon: Icon, active = false, onClick, testId }: { label: string; icon: LucideIcon; active?: boolean; onClick: () => void; testId?: string }) {
  return (
    <button
      type="button" onClick={onClick} aria-label={label} aria-current={active ? "page" : undefined} data-testid={testId}
      className={cn("group relative flex size-9 shrink-0 items-center justify-center rounded-md transition-colors",
        active ? "bg-accent-signal/15 text-accent-signal" : "text-muted-foreground hover:bg-accent-signal/10 hover:text-foreground")}
    >
      <Icon className="size-[18px]" strokeWidth={1.75} />
      <span role="tooltip" className="pointer-events-none absolute left-[46px] z-50 rounded-md border border-graphite/40 bg-popover px-2 py-1 font-mono text-[0.65rem] whitespace-nowrap text-popover-foreground opacity-0 shadow-md transition-opacity duration-150 group-hover:opacity-100 group-focus-visible:opacity-100">{label}</span>
    </button>
  );
}

/** v1's left icon rail, with this app's destinations plus the thread list, a new chat and the theme toggle. */
export function NavRail({ activeTab, onChange, onThreads, onNew, glass = false }: {
  activeTab: Tab; onChange: (t: Tab) => void; onThreads: () => void; onNew: () => void; glass?: boolean;
}) {
  return (
    <nav aria-label="Views" className={cn("relative z-20 flex h-screen w-[52px] shrink-0 flex-col items-center gap-1 border-r py-3", glass ? "border-graphite/20 bg-card/60 backdrop-blur-md" : "border-graphite/30 bg-void")}>
      <RailButton label="Threads" icon={PanelLeft} onClick={onThreads} testId="nav-rail-threads" />
      <RailButton label="New chat" icon={SquarePen} onClick={onNew} testId="nav-rail-new" />
      <div className="my-1 h-px w-6 bg-graphite/30" />
      {NAV_ITEMS.map((i) => <RailButton key={i.value} label={i.label} icon={i.icon} active={activeTab === i.value} onClick={() => onChange(i.value)} testId={`nav-rail-${i.value}`} />)}
      <div className="mt-auto"><ThemeToggle /></div>
    </nav>
  );
}
