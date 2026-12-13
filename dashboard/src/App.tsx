import { useCallback, useEffect, useMemo, useState } from "react";
import { OniApi, type Health, type PendingApproval, type Thread } from "./api";
import { AgentPane } from "./components/AgentPane";
import { Background } from "./components/Background";
import { Board } from "./components/Board";
import { bubblesFrom, GlassChat, type Bubble } from "./components/GlassChat";
import { HistoryTabs } from "./components/HistoryTabs";
import { Landing } from "./components/Landing";
import { Media } from "./components/Media";
import { Memory } from "./components/Memory";
import { NavRail, type Tab } from "./components/nav/NavRail";
import { SplitView } from "./components/SplitView";
import { ThreadDrawer } from "./components/ThreadDrawer";
import { Usage } from "./components/Usage";
import { VaultPane } from "./components/VaultPane";
import { useTheme } from "./lib/theme";
import { LiveBus } from "./live";
import { useChat } from "./useChat";
import { useVoice } from "./useVoice";
import heroPoster from "./assets/landing-hero.jpg";
import heroVideo from "./assets/landing-hero.mp4";

// The wallpaper's own letterbox colour (sampled from the asset), so the bars around the video vanish into it.
const LETTERBOX = "#050105";
const reduceMotion = () => typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

export default function App() {
  const api = useMemo(() => new OniApi(), []);
  const bus = useMemo(() => new LiveBus(api), [api]);
  const { resolvedTheme } = useTheme();
  const [threads, setThreads] = useState<Thread[]>([]);
  const [active, setActive] = useState<string | null>(null);  // null = the wallpaper start screen
  const [health, setHealth] = useState<Health | null>(null);
  const [tab, setTab] = useState<Tab>("chat");
  const [drawer, setDrawer] = useState(false);
  const [pending, setPending] = useState<{ threadId: string; prompt: string } | null>(null);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [busy, setBusy] = useState<Set<string>>(new Set());

  const refresh = useCallback(async () => {
    if (document.hidden) return;
    try {
      const [t, h] = await Promise.all([api.threads(), api.health()]);
      setThreads(t); setHealth(h);
    } catch { setHealth(null); }
  }, [api]);
  useEffect(() => { void refresh(); const id = setInterval(refresh, 5000); return () => clearInterval(id); }, [refresh]);

  const current = threads.find((t) => t.id === active);
  const chat = useChat(api, active, !!current?.running);
  const voice = useVoice(api, useCallback((tid: string) => { setActive(tid); setTab("chat"); void refresh(); }, [refresh]));

  // One live feed for the whole app: which threads are busy, and which approvals are waiting (typed and voice turns alike).
  useEffect(() => {
    const loadApprovals = () => api.approvals().then(setApprovals).catch(() => undefined);
    void loadApprovals();
    const off = bus.subscribe((e) => {
      const tid = e.data.thread_id as string | undefined;
      if (e.type === "turn_started" && tid) setBusy((b) => new Set(b).add(tid));
      else if ((e.type === "result" || e.type === "error") && tid) setBusy((b) => { const n = new Set(b); n.delete(tid); return n; });
      else if (e.type === "approval_request") void loadApprovals();
      else if (e.type === "approval_resolved") setApprovals((a) => a.filter((x) => x.id !== e.data.id));
    });
    bus.start();
    return () => { off(); bus.stop(); };
  }, [api, bus]);

  const send = useCallback(async (text: string) => {
    voice.clear();
    if (active) { void chat.send(text); return; }
    const t = await api.newThread(text.slice(0, 48));
    setPending({ threadId: t.id, prompt: text });
    setActive(t.id); void refresh();
  }, [active, api, chat, refresh, voice]);

  // A first message from the start screen: wait until the new thread's (empty) history has loaded, then send it.
  useEffect(() => {
    if (pending && chat.ready && active === pending.threadId) { void chat.send(pending.prompt); setPending(null); }
  }, [pending, chat, active]);

  const newChat = () => { setActive(null); setTab("chat"); setDrawer(false); voice.clear(); };
  const remove = async (id: string) => { await api.deleteThread(id); if (active === id) setActive(null); await refresh(); };

  const onChatTab = tab === "chat";
  const landing = onChatTab && active === null;
  const split = onChatTab && active !== null;
  const dark = resolvedTheme === "dark";
  const voiceMode = voice.phase !== "idle" || voice.lines.length > 0;
  const bubbles: Bubble[] = voiceMode ? voice.lines.map((l) => ({ id: `v${l.id}`, who: l.who, text: l.text })) : bubblesFrom(chat.view.items);
  const running = chat.view.running || (active !== null && busy.has(active));
  const mine = approvals.filter((a) => !active || a.thread_id === active);
  const notice = voice.error ?? chat.error;
  const voiceControls = { phase: voice.phase, speaking: voice.speaking, credits: voice.credits, start: () => void voice.start(), stop: () => void voice.stop() };

  return (
    <div className="relative flex h-screen overflow-hidden bg-background" style={{ background: landing && dark ? LETTERBOX : undefined }}>
      {landing && dark && (reduceMotion()
        ? <img src={heroPoster} alt="" className="fixed inset-0 z-0 h-full w-full object-contain" />
        : <video className="fixed inset-0 z-0 h-full w-full object-contain" src={heroVideo} poster={heroPoster} autoPlay loop muted playsInline aria-hidden />)}
      {split && <div className="split-backdrop" style={{ backgroundImage: `url(${heroPoster})` }} aria-hidden />}

      <NavRail activeTab={tab} onChange={(t) => { setTab(t); setDrawer(false); }} onThreads={() => setDrawer((d) => !d)} onNew={newChat} glass={landing} />
      {drawer && <ThreadDrawer threads={threads} active={active} onSelect={(id) => { setActive(id); setTab("chat"); setDrawer(false); voice.clear(); }} onNew={newChat} onDelete={remove} onClose={() => setDrawer(false)} />}

      <main className="relative z-10 min-w-0 flex-1">
        {!health && <div className="absolute inset-x-0 top-0 z-30 bg-alarm/20 px-3 py-1 text-center text-xs text-foreground">Can't reach the backend. Start it with `oni-server`.</div>}
        {landing && <Landing onSend={(t) => void send(t)} voice={voiceControls} notice={notice} />}
        {split && (
          <div className="dark h-full">
            <SplitView
              a={<VaultPane api={api} bus={bus} />}
              b={<AgentPane api={api} bus={bus} />}
              c={<GlassChat bubbles={bubbles} running={running} tainted={chat.view.tainted} approvals={mine} notice={notice}
                            onSend={(t) => void send(t)} onStop={() => void chat.stop()} onAnswer={(id, ok) => void chat.answer(id, ok)} voice={voiceControls} />}
            />
          </div>
        )}
        {!onChatTab && (
          <div className="flex h-full min-h-0 flex-col">
            <div className="flex items-center justify-end px-4 pt-2"><Usage health={health} /></div>
            <div className="min-h-0 flex-1">
              {tab === "history" ? <HistoryTabs api={api} chat={chat} />
                : <div className="legacy">{tab === "board" ? <Board api={api} /> : tab === "memory" ? <Memory api={api} /> : tab === "background" ? <Background api={api} /> : <Media api={api} />}</div>}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
