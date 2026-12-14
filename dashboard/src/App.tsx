import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Mic, Square } from "lucide-react";
import { type Health, type PendingApproval, type Thread } from "./api";
import { AgentPane } from "./components/AgentPane";
import { Background } from "./components/Background";
import { AutomationsPanel } from "./components/automations/AutomationsPanel";
import { KanbanBoard } from "./components/board/KanbanBoard";
import { CalendarPanel } from "./components/calendar/CalendarPanel";
import { ChatPanel } from "./components/chat/ChatPanel";
import { InterruptGate } from "./components/chat/InterruptGate";
import { CostPanel } from "./components/cost/CostPanel";
import { HistoryPanel } from "./components/history/HistoryPanel";
import { JournalPanel } from "./components/journal/JournalPanel";
import { Media } from "./components/Media";
import { BrandMark } from "./components/nav/BrandMark";
import { NavRail, type Tab } from "./components/nav/NavRail";
import { TrailingCursor } from "./components/nav/TrailingCursor";
import { SplitView } from "./components/SplitView";
import { ThreadDrawer } from "./components/ThreadDrawer";
import { Tabs, TabsContent } from "./components/ui/tabs";
import { Usage } from "./components/Usage";
import { VaultPane } from "./components/VaultPane";
import { abandonLiveTurn, gatePayload, getActiveThread, oni, ownsApproval, setActiveThreadId, watchActiveThread } from "./lib/api";
import { useTheme } from "./lib/theme";
import { LiveBus } from "./live";
import { useVoice, type VoiceControls } from "./useVoice";
import heroPoster from "./assets/landing-hero.jpg";
import heroVideo from "./assets/landing-hero.mp4";

// The wallpaper's own letterbox colour (sampled from the asset), so the bars around the video vanish into it.
const LETTERBOX = "#050105";
const reduceMotion = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

/** Where the (single, long-lived) chat panel is shown: the full screen on the home view, a pane in the split view. */
function ChatSlot({ host }: { host: HTMLElement }) {
  const slot = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { slot.current?.appendChild(host); }, [host]);
  return <div ref={slot} className="h-full min-h-0" />;
}

function VoiceDock({ voice, notice }: { voice: VoiceControls; notice: string | null }) {
  const live = voice.phase === "live", connecting = voice.phase === "connecting";
  return (
    <div className="pointer-events-none absolute right-4 top-3 z-30 flex flex-col items-end gap-1">
      <button
        type="button" disabled={connecting} onClick={() => (live ? voice.stop() : voice.start())} data-testid="voice-dock"
        aria-label={live ? "End voice conversation" : "Start voice conversation"}
        title={voice.credits != null ? `${voice.credits.toLocaleString()} voice credits left` : "Talk to Oni"}
        className={`pointer-events-auto flex items-center gap-1.5 rounded-full border border-graphite/40 bg-card/80 px-3 py-1.5 text-xs backdrop-blur-md hover:bg-card ${live ? "text-accent-signal" : "text-muted-foreground"}`}
      >
        {live ? <Square className="size-3 fill-current" /> : <Mic className="size-3.5" />}
        {live ? (voice.speaking ? "Oni is speaking · end" : "Listening · end") : connecting ? "Connecting…" : "Talk"}
      </button>
      {notice && <div className="pointer-events-auto max-w-xs rounded-xl border border-alarm/50 bg-alarm/15 px-3 py-1.5 text-xs text-foreground">{notice}</div>}
    </div>
  );
}

export default function App() {
  const api = oni;
  const bus = useMemo(() => new LiveBus(api), [api]);
  const { resolvedTheme } = useTheme();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [active, setActive] = useState<string | null>(getActiveThread());  // null = the home view
  const [chatKey, setChatKey] = useState(0);  // bumps only when the user opens another thread: a first message must not remount the chat
  const [health, setHealth] = useState<Health | null>(null);
  const [tab, setTab] = useState<Tab>("chat");
  const [drawer, setDrawer] = useState(false);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [turnTick, setTurnTick] = useState(0);  // a finished turn may have changed the board, calendar or journal: those panels reload
  const [voiceNotice, setVoiceNotice] = useState<string | null>(null);

  // One chat panel for the whole session. It is rendered into a detached node that moves between the home view and the
  // split view, so switching views never remounts it (a remount would reload history and drop a reply mid-stream).
  const host = useMemo(() => { const el = document.createElement("div"); el.className = "h-full min-h-0"; return el; }, []);

  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try {
      const [t, h] = await Promise.all([api.threads(), api.health()]);
      setThreads(t); setHealth(h);
    } catch { setHealth(null); }
  }, [api]);
  useEffect(() => { void refresh(); const id = setInterval(refresh, 5000); return () => clearInterval(id); }, [refresh]);

  // The chat creates a thread on a first message; the app only has to notice.
  useEffect(() => watchActiveThread((id) => { setActive(id); void refresh(); }), [refresh]);

  const open = useCallback((id: string | null) => {
    abandonLiveTurn();
    setActiveThreadId(id);
    setChatKey((k) => k + 1);
    setTab("chat"); setDrawer(false);
  }, []);
  const voice = useVoice(api, useCallback((tid: string) => { open(tid); void refresh(); }, [open, refresh]));

  // The live feed tells us about approvals raised by turns this chat didn't start (voice, automations, another client).
  useEffect(() => {
    const loadApprovals = () => api.approvals().then(setApprovals).catch(() => undefined);
    void loadApprovals();
    const off = bus.subscribe((e) => {
      if (e.type === "approval_request") void loadApprovals();
      else if (e.type === "approval_resolved") setApprovals((a) => a.filter((x) => x.id !== e.data.id));
      else if (e.type === "result" || e.type === "error") setTurnTick((n) => n + 1);
    });
    bus.start();
    return () => { off(); bus.stop(); };
  }, [api, bus]);

  useEffect(() => { setVoiceNotice(voice.error); }, [voice.error]);

  const remove = async (id: string) => { await api.deleteThread(id); if (active === id) open(null); await refresh(); };

  const onChatTab = tab === "chat";
  const landing = onChatTab && active === null;
  const split = onChatTab && active !== null;
  const dark = resolvedTheme === "dark";
  const foreign = approvals.filter((a) => !ownsApproval(a.id));
  const voiceControls: VoiceControls = { phase: voice.phase, speaking: voice.speaking, credits: voice.credits, start: () => void voice.start(), stop: () => void voice.stop() };

  const approvalStrip = foreign.length > 0 && (
    <div className="absolute inset-x-0 top-0 z-30 mx-auto flex max-w-xl flex-col gap-2 p-3" data-testid="foreign-approvals">
      {foreign.map((a) => (
        <InterruptGate key={a.id} payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })}
          onApprove={() => void api.answer(a.id, true)} onDecline={() => void api.answer(a.id, false)} />
      ))}
    </div>
  );

  return (
    <div className="relative flex h-screen overflow-hidden bg-background" style={{ background: landing && dark ? LETTERBOX : undefined }}>
      {landing && dark && (reduceMotion()
        ? <img src={heroPoster} alt="" className="fixed inset-0 z-0 h-full w-full object-contain" />
        : <video className="fixed inset-0 z-0 h-full w-full object-contain" src={heroVideo} poster={heroPoster} autoPlay loop muted playsInline aria-hidden />)}
      {split && <div className="split-backdrop" style={{ backgroundImage: `url(${heroPoster})` }} aria-hidden />}
      <TrailingCursor />

      <NavRail activeTab={tab} onChange={(t) => { setTab(t); setDrawer(false); }} onThreads={() => setDrawer((d) => !d)} onNew={() => open(null)} glass={landing} />
      {drawer && <ThreadDrawer threads={threads} active={active} onSelect={(id) => open(id)} onNew={() => open(null)} onDelete={remove} onClose={() => setDrawer(false)} />}

      {/* The chat panel itself lives here, always mounted; the slots below show it. */}
      {createPortal(<ChatPanel key={chatKey} greetingName="Mohit" />, host)}

      <main className="relative z-10 min-w-0 flex-1">
        {!health && <div className="absolute inset-x-0 top-0 z-30 bg-alarm/20 px-3 py-1 text-center text-xs text-foreground">Can't reach the backend. Start it with `oni-server`.</div>}
        {approvalStrip}
        {landing && <ChatSlot host={host} />}
        {split && (
          <div className="dark h-full">
            <SplitView a={<VaultPane api={api} bus={bus} />} b={<AgentPane api={api} bus={bus} />} c={<ChatSlot host={host} />} />
          </div>
        )}
        {onChatTab && <VoiceDock voice={voiceControls} notice={voiceNotice} />}
        {!onChatTab && (
          <div className="flex h-full min-h-0 flex-col gap-4 p-4">
            <header className="flex items-center justify-between gap-3">
              <div className="flex min-w-0 items-center gap-3">
                <BrandMark />
                <h1 className="font-heading text-lg font-semibold tracking-tight">Oni</h1>
              </div>
              <Usage health={health} />
            </header>
            <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} className="min-h-0 flex-1">
              <TabsContent value="history" className="min-h-0"><HistoryPanel key={`${active ?? "none"}-${turnTick}`} threadId={active ?? undefined} /></TabsContent>
              <TabsContent value="journal" className="min-h-0"><JournalPanel key={`j-${turnTick}`} /></TabsContent>
              <TabsContent value="cost" className="min-h-0"><CostPanel key={`c-${turnTick}`} /></TabsContent>
              <TabsContent value="board" className="h-full min-h-0"><KanbanBoard key={`b-${turnTick}`} /></TabsContent>
              <TabsContent value="calendar" className="min-h-0"><CalendarPanel key={`k-${turnTick}`} /></TabsContent>
              <TabsContent value="automations" className="min-h-0"><AutomationsPanel key={`a-${turnTick}`} /></TabsContent>
              <TabsContent value="background" className="min-h-0 overflow-y-auto"><div className="legacy"><Background api={api} /></div></TabsContent>
              <TabsContent value="media" className="min-h-0 overflow-y-auto"><div className="legacy"><Media api={api} /></div></TabsContent>
            </Tabs>
          </div>
        )}
      </main>
    </div>
  );
}
