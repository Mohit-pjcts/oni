import { isPhone } from "@/lib/phone";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Health, PendingApproval } from "./api";
import { InterruptGate } from "./components/chat/InterruptGate";
import { EngineNotice } from "./components/EngineNotice";
import { Palette } from "./components/shell/Palette";
import { PhoneBar } from "./components/shell/PhoneBar";
import { Shortcuts } from "./components/shell/Shortcuts";
import { TopBar } from "./components/shell/TopBar";
import { StageStrip } from "./components/stage/StageStrip";
import { StreamPanel } from "./components/stream/StreamPanel";
import { question } from "./components/stream/say";
import { Button } from "./components/ui/Button";
import { Dialog } from "./components/ui/Dialog";
import { RenderBoundary } from "./components/ui/RenderBoundary";
import { oni } from "./lib/api";
import { chatBus } from "./lib/chatBus";
import { later, type Later } from "./lib/later";
import { PanelContext } from "./lib/panel";
import { PLACES, usePlace, type Tab } from "./lib/places";
import { recall, remember, useRemembered } from "./lib/remember";
import { useShortcuts } from "./lib/shortcuts";
import { LiveBus } from "./live";
import { useVoice, type VoiceControls } from "./useVoice";

// Only the conversation is in the first download. The map follows it, and the other pages once the browser has nothing better to do.
const MapStage = later(() => import("./components/map/MapStage"));
const PAGES: Record<Exclude<Tab, "chat">, Later<object>> = {
  calendar: later(() => import("./components/calendar/CalendarPanel"), "Calendar"),
  board: later(() => import("./components/board/KanbanBoard"), "The board"),
  journal: later(() => import("./components/journal/JournalPanel"), "The journal"),
  background: later(() => import("./components/Background"), "Brief & alerts"),
  automations: later(() => import("./components/automations/AutomationsPanel"), "Automations"),
  media: later(() => import("./components/media/Media"), "Media"),
  cost: later(() => import("./components/cost/CostPanel"), "Cost"),
};

/** Health, and whether Oni is really unreachable: one slow or missed answer is not an outage, and before the first there is nothing to say. */
function useHealth() {
  const [health, setHealth] = useState<Health | null>(null);
  const [lost, setLost] = useState(false);
  const misses = useRef(0);
  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try { setHealth(await oni.health()); misses.current = 0; setLost(false); }
    catch { if (++misses.current >= 2) { setLost(true); setHealth(null); } }
  }, []);
  // Every 5 seconds, and sooner while a miss is being checked.
  useEffect(() => { void refresh(); let n = 0; const id = setInterval(() => { if (++n % 4 === 0 || misses.current === 1) void refresh(); }, 1250); return () => clearInterval(id); }, [refresh]);
  return { health, lost };
}

/** What Oni is waiting for you to decide, wherever it was asked: chat, voice, an automation, the phone. */
function useApprovals(bus: LiveBus) {
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [turnTick, setTurnTick] = useState(0);  // a finished turn may have changed the board, calendar or journal: open tabs reload
  useEffect(() => {
    const load = () => oni.approvals().then(setApprovals).catch(() => undefined);
    void load();
    const off = bus.subscribe((e) => {
      if (e.type === "approval_request") void load();
      else if (e.type === "approval_resolved") setApprovals((a) => a.filter((x) => x.id !== e.data.id));
      else if (e.type === "result" || e.type === "error") { setTurnTick((n) => n + 1); void load(); }
    });
    bus.start();
    return () => { off(); bus.stop(); };
  }, [bus]);
  return { approvals, turnTick };
}

type View = "both" | "read" | "map";

export default function App() {
  const bus = useMemo(() => new LiveBus(oni), []);
  const { health, lost } = useHealth();
  const { approvals, turnTick } = useApprovals(bus);
  const [tab, setTab] = usePlace();
  const [view, setViewNow] = useState<View>(() => (recall<View>("oni-view", "both") === "read" ? "read" : "both"));
  const [dialog, setDialog] = useState<"palette" | "keys" | "approvals" | null>(null);
  const [single, setSingle] = useRemembered("oni-single-keys", true);
  const [opened, setOpened] = useState<Tab[]>([tab]);
  const [desktopMap, setDesktopMap] = useState(false);
  const mapWanted = view === "map" || desktopMap;
  const column = useRef<HTMLElement>(null);
  const voice = useVoice(oni);

  const chat = tab === "chat";
  const go = useCallback((t: Tab) => { setTab(t); setViewNow((v) => (v === "map" ? "both" : v)); }, [setTab]);
  const setView = useCallback((v: View) => { setViewNow(v); if (v !== "map") remember("oni-view", v); }, []);
  const toggleReading = useCallback(() => setView(view === "read" ? "both" : "read"), [view, setView]);
  const toggleMap = useCallback(() => { setTab("chat"); setView(view === "map" ? "both" : "map"); }, [view, setView, setTab]);

  useEffect(() => { setOpened((o) => (o.includes(tab) ? o : [...o, tab])); document.title = tab === "chat" ? "Oni" : `${PLACES.find((p) => p.value === tab)!.label} · Oni`; }, [tab]);
  // A phone only needs the graph and GPU while the full map is open.
  useEffect(() => {
    if (!chat || view === "read") return;
    const update = () => setDesktopMap(!isPhone());
    const scale = new MutationObserver(update);
    scale.observe(document.documentElement, { attributes: true, attributeFilter: ["style"] });
    const id = setTimeout(update, 60);
    window.addEventListener("resize", update);
    return () => { clearTimeout(id); scale.disconnect(); window.removeEventListener("resize", update); };
  }, [chat, view]);
  // Ready before they are asked for: opening a page is then instant, and still works if Oni has stopped answering by then.
  useEffect(() => { const id = setTimeout(() => { for (const page of Object.values(PAGES)) void page.preload(); }, 2500); return () => clearTimeout(id); }, []);
  useEffect(() => { if (dialog === "approvals" && !approvals.length) setDialog(null); }, [dialog, approvals.length]);

  const inChat = (fn: () => void) => () => { go("chat"); setTimeout(fn, 0); };
  useShortcuts({
    palette: () => setDialog((d) => (d === "palette" ? null : "palette")), help: () => setDialog("keys"), go,
    compose: inChat(() => chatBus.send({ do: "compose" })), search: inChat(() => chatBus.send({ do: "search" })), spaces: inChat(() => chatBus.send({ do: "spaces" })),
    reading: () => { if (chat) toggleReading(); }, map: toggleMap,
  }, single);

  const voiceControls: VoiceControls = { phase: voice.phase, speaking: voice.speaking, credits: voice.credits, start: () => void voice.start(), stop: () => void voice.stop() };
  const elsewhere = chat && view !== "map" ? [] : approvals;  // in the conversation the question stands under its message

  return (
    <div className="shell" data-place={chat ? "chat" : "page"} data-view={view}>
      <TopBar tab={tab} onChange={go} health={health} reading={view === "read"} onReading={toggleReading} onMap={toggleMap} onPalette={() => setDialog("palette")} waiting={approvals.length} onWaiting={() => setDialog("approvals")} />
      <div className="notices">
        {lost && <div role="status" className="notice"><p><strong>Oni isn't answering.</strong> Start it on the Mac with <code>oni-server</code>. This page reconnects by itself, and what you write here is kept.</p></div>}
        {health && <EngineNotice health={health} />}
        {voice.error && <div role="alert" className="notice"><p><strong>Talk stopped.</strong> {voice.error}</p></div>}
        {elsewhere.length > 0 && (
          <div className="notice" data-tone="ask" role="status" data-testid="foreign-approvals">
            <p><strong>Oni is waiting for you.</strong> {question(elsewhere[0].tool, elsewhere[0].input).title}{elsewhere.length > 1 && ` And ${elsewhere.length - 1} more.`}</p>
            <Button kind="primary" onClick={() => setDialog("approvals")}>Look at it</Button>
          </div>
        )}
      </div>

      <StageStrip api={oni} bus={bus} />
      <main ref={column} className="column" hidden={!chat}><StreamPanel voice={voiceControls} offline={lost} /></main>
      {opened.filter((t): t is keyof typeof PAGES => t !== "chat").map((t) => {
        const Panel = PAGES[t], visible = t === tab;
        return (
          <main key={t} className="page" hidden={!visible} data-testid={`page-${t}`}>
            <PanelContext.Provider value={{ visible, tick: turnTick }}>
              <RenderBoundary what="This page"><Panel /></RenderBoundary>
            </PanelContext.Provider>
          </main>
        );
      })}
      {/* After the conversation, so that the keyboard reaches what you came for first. */}
      {mapWanted && <div className="ground" hidden={!chat || view === "read"}><RenderBoundary what="The map" quiet><MapStage api={oni} bus={bus} column={column} open={view === "map"} onOpen={(on) => setView(on ? "map" : "both")} /></RenderBoundary></div>}
      <PhoneBar tab={tab} onChange={go} health={health} />

      {dialog === "palette" && <Palette onClose={() => setDialog(null)} go={go} onReading={toggleReading} onMap={toggleMap} onHelp={() => setDialog("keys")} reading={view === "read"} />}
      {dialog === "keys" && <Shortcuts onClose={() => setDialog(null)} single={single} onSingle={setSingle} />}
      {dialog === "approvals" && approvals.length > 0 && (
        <Dialog title={approvals.length === 1 ? "Oni is asking" : `Oni is asking ${approvals.length} things`} onClose={() => setDialog(null)} width="42rem" testId="approvals">
          {approvals.map((a) => (
            <InterruptGate key={a.id} tool={a.tool} input={a.input} reason={a.reason} onApprove={() => void oni.answer(a.id, true)} onDecline={() => void oni.answer(a.id, false)} />
          ))}
        </Dialog>
      )}
    </div>
  );
}
