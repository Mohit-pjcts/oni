import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { type Health, type PendingApproval } from "./api";
import { AgentPane } from "./components/AgentPane";
import { Background } from "./components/Background";
import { AutomationsPanel } from "./components/automations/AutomationsPanel";
import { KanbanBoard } from "./components/board/KanbanBoard";
import { CalendarPanel } from "./components/calendar/CalendarPanel";
import { StreamPanel } from "./components/stream/StreamPanel";
import { InterruptGate } from "./components/chat/InterruptGate";
import { CostPanel } from "./components/cost/CostPanel";
import { HistoryPanel } from "./components/history/HistoryPanel";
import { JournalPanel } from "./components/journal/JournalPanel";
import { Media } from "./components/Media";
import { BrandMark } from "./components/nav/BrandMark";
import { NavRail, type Tab } from "./components/nav/NavRail";
import { TrailingCursor } from "./components/nav/TrailingCursor";
import { SplitView } from "./components/SplitView";
import { Tabs, TabsContent } from "./components/ui/tabs";
import { Usage } from "./components/Usage";
import { VaultPane } from "./components/VaultPane";
import { gatePayload, oni } from "./lib/api";
import { LiveBus } from "./live";
import { useVoice, type VoiceControls } from "./useVoice";
import heroPoster from "./assets/landing-hero.jpg";

function ChatSlot({ host }: { host: HTMLElement }) {
  const slot = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { slot.current?.appendChild(host); }, [host]);
  return <div ref={slot} className="h-full min-h-0" />;
}

export default function App() {
  const api = oni;
  const bus = useMemo(() => new LiveBus(api), [api]);
  const [focus, setFocus] = useState<string | null>(null);
  const scopedBus = useMemo<Pick<LiveBus, "subscribe">>(() => ({
    subscribe: (fn) => bus.subscribe((event) => {
      if (focus === null || event.data.space === focus) fn(event);
    }),
  }), [bus, focus]);
  const [health, setHealth] = useState<Health | null>(null);
  const [tab, setTab] = useState<Tab>("chat");
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [turnTick, setTurnTick] = useState(0);  // a finished turn may have changed the board, calendar or journal: those panels reload
  const host = useMemo(() => { const el = document.createElement("div"); el.className = "h-full min-h-0"; return el; }, []);

  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try {
      setHealth(await api.health());
    } catch { setHealth(null); }
  }, [api]);
  useEffect(() => { void refresh(); const id = setInterval(refresh, 5000); return () => clearInterval(id); }, [refresh]);

  const voice = useVoice(api, useCallback(() => {}, []));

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

  const onChatTab = tab === "chat";
  const voiceControls: VoiceControls = { phase: voice.phase, speaking: voice.speaking, credits: voice.credits, start: () => void voice.start(), stop: () => void voice.stop() };

  const approvalStrip = !onChatTab && approvals.length > 0 && (
    <div className="absolute inset-x-0 top-0 z-30 mx-auto flex max-w-xl flex-col gap-2 p-3" data-testid="foreign-approvals">
      {approvals.map((a) => (
        <InterruptGate key={a.id} payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })}
          onApprove={() => void api.answer(a.id, true)} onDecline={() => void api.answer(a.id, false)} />
      ))}
    </div>
  );

  return (
    <div className="relative flex h-screen overflow-hidden bg-background">
      {onChatTab && <div className="split-backdrop" style={{ backgroundImage: `url(${heroPoster})` }} aria-hidden />}
      <TrailingCursor />
      <NavRail activeTab={tab} onChange={setTab} />
      {createPortal(<StreamPanel voice={voiceControls} onFocus={setFocus} />, host)}

      <main className="relative z-10 min-w-0 flex-1">
        {!health && <div className="absolute inset-x-0 top-0 z-30 bg-alarm/20 px-3 py-1 text-center text-xs text-foreground">Can't reach the backend. Start it with `oni-server`.</div>}
        {approvalStrip}
        {onChatTab && (
          <div className="dark h-full">
            <SplitView a={<VaultPane api={api} bus={scopedBus} scope={focus} />} b={<AgentPane api={api} bus={scopedBus} scope={focus} />} c={<ChatSlot host={host} />} />
          </div>
        )}
        {voice.error && <div role="alert" className="absolute right-4 top-2 z-30 max-w-xs rounded bg-card px-3 py-1 text-xs text-alarm">{voice.error}</div>}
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
              <TabsContent value="history" className="min-h-0"><HistoryPanel key={turnTick} /></TabsContent>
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
