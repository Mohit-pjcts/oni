import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { type Health, type PendingApproval } from "./api";
import { Background } from "./components/Background";
import { AutomationsPanel } from "./components/automations/AutomationsPanel";
import { KanbanBoard } from "./components/board/KanbanBoard";
import { CalendarPanel } from "./components/calendar/CalendarPanel";
import { StreamPanel } from "./components/stream/StreamPanel";
import { InterruptGate } from "./components/chat/InterruptGate";
import { CostPanel } from "./components/cost/CostPanel";
import { JournalPanel } from "./components/journal/JournalPanel";
import { MapStage } from "./components/map/MapStage";
import { Media } from "./components/Media";
import { OutageBanner } from "./components/OutageBanner";
import { TopBar, type Tab } from "./components/shell/TopBar";
import { Tabs, TabsContent } from "./components/ui/tabs";
import { gatePayload, oni } from "./lib/api";
import { LiveBus } from "./live";
import { useVoice, type VoiceControls } from "./useVoice";

function ChatSlot({ host }: { host: HTMLElement }) {
  const slot = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { slot.current?.appendChild(host); }, [host]);
  return <div ref={slot} className="h-full min-h-0" />;
}

/** Health, and whether Oni is really unreachable: one slow or missed answer is not an outage, and before the first there is nothing to say. */
function useHealth() {
  const [health, setHealth] = useState<Health | null>(null);
  const [lost, setLost] = useState(false);
  const misses = useRef(0);
  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try { setHealth(await oni.health()); misses.current = 0; setLost(false); }
    catch { if (++misses.current >= 2) { setLost(true); setHealth(null); } else setTimeout(() => void refresh(), 1200); }
  }, []);
  useEffect(() => { void refresh(); const id = setInterval(() => void refresh(), 5000); return () => clearInterval(id); }, [refresh]);
  return { health, lost };
}

export default function App() {
  const api = oni;
  const bus = useMemo(() => new LiveBus(api), [api]);
  const { health, lost } = useHealth();
  const [tab, setTab] = useState<Tab>("chat");
  const [mapOpen, setMapOpen] = useState(false);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [turnTick, setTurnTick] = useState(0);  // a finished turn may have changed the board, calendar or journal: those panels reload
  const host = useMemo(() => { const el = document.createElement("div"); el.className = "h-full min-h-0"; return el; }, []);
  const column = useRef<HTMLElement>(null);
  const voice = useVoice(api);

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

  const chat = tab === "chat";
  const voiceControls: VoiceControls = { phase: voice.phase, speaking: voice.speaking, credits: voice.credits, start: () => void voice.start(), stop: () => void voice.stop() };

  return (
    <div className="shell" data-view={chat ? "map" : "page"} data-map-open={(chat && mapOpen) || undefined}>
      {createPortal(<StreamPanel voice={voiceControls} />, host)}
      <TopBar tab={tab} onChange={(t) => { setTab(t); setMapOpen(false); }} health={health} />
      {(lost || health?.outage || voice.error) && (
        <div className="notices">
          {lost && <div role="status" className="notice-line"><strong>Oni isn't answering.</strong> Start it on the Mac with <code>oni-server</code>. This page reconnects by itself.</div>}
          {health?.outage && <OutageBanner outage={health.outage} />}
          {voice.error && <div role="alert" className="notice-line"><strong>Talk stopped.</strong> {voice.error}</div>}
        </div>
      )}
      {chat ? (
        <>
          <MapStage api={api} bus={bus} column={column} open={mapOpen} onOpen={setMapOpen} />
          <main ref={column} className="column"><ChatSlot host={host} /></main>
        </>
      ) : (
        <main className="page">
          {approvals.length > 0 && (
            <div className="foreign-approvals" data-testid="foreign-approvals">
              {approvals.map((a) => (
                <InterruptGate key={a.id} payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })}
                  onApprove={() => void api.answer(a.id, true)} onDecline={() => void api.answer(a.id, false)} />
              ))}
            </div>
          )}
          <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} className="min-h-0 flex-1">
            <TabsContent value="journal" className="min-h-0"><JournalPanel key={`j-${turnTick}`} /></TabsContent>
            <TabsContent value="cost" className="min-h-0"><CostPanel key={`c-${turnTick}`} /></TabsContent>
            <TabsContent value="board" className="h-full min-h-0"><KanbanBoard key={`b-${turnTick}`} /></TabsContent>
            <TabsContent value="calendar" className="min-h-0"><CalendarPanel key={`k-${turnTick}`} /></TabsContent>
            <TabsContent value="automations" className="min-h-0"><AutomationsPanel key={`a-${turnTick}`} /></TabsContent>
            <TabsContent value="background" className="min-h-0 overflow-y-auto"><div className="legacy"><Background api={api} /></div></TabsContent>
            <TabsContent value="media" className="min-h-0 overflow-y-auto"><div className="legacy"><Media api={api} /></div></TabsContent>
          </Tabs>
        </main>
      )}
    </div>
  );
}
