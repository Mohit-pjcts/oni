import { useCallback, useEffect, useMemo, useState } from "react";
import { OniApi, type Health, type Thread } from "./api";
import { Chat } from "./components/Chat";
import { Board } from "./components/Board";
import { Background } from "./components/Background";
import { Memory } from "./components/Memory";
import { History } from "./components/History";
import { Media } from "./components/Media";
import { Sidebar } from "./components/Sidebar";
import { Usage } from "./components/Usage";
import { Voice } from "./components/Voice";

export default function App() {
  const api = useMemo(() => new OniApi(), []);
  const [threads, setThreads] = useState<Thread[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [tab, setTab] = useState<"chat" | "board" | "memory" | "background" | "media" | "history" | "voice">("chat");

  const refresh = useCallback(async () => {
    try {
      const [t, h] = await Promise.all([api.threads(), api.health()]);
      setThreads(t);
      setHealth(h);
    } catch {
      setHealth(null);
    }
  }, [api]);

  useEffect(() => {
    void refresh();
    const id = setInterval(refresh, 5000);
    return () => clearInterval(id);
  }, [refresh]);

  useEffect(() => {
    if (!active && threads.length) setActive(threads[0].id);
  }, [threads, active]);

  const create = async () => {
    const t = await api.newThread("New thread");
    await refresh();
    setActive(t.id);
    setTab("chat");
  };

  const remove = async (id: string) => {
    await api.deleteThread(id);
    if (active === id) setActive(null);
    await refresh();
  };

  const current = threads.find((t) => t.id === active);

  return (
    <div className="app">
      <Sidebar threads={threads} active={active} onSelect={(id) => { setActive(id); setTab("chat"); }} onNew={create} onDelete={remove} />
      <main>
        <header>
          <nav>
            <button className={tab === "chat" ? "tab on" : "tab"} onClick={() => setTab("chat")}>Chat</button>
            <button className={tab === "board" ? "tab on" : "tab"} onClick={() => setTab("board")}>Board</button>
            <button className={tab === "memory" ? "tab on" : "tab"} onClick={() => setTab("memory")}>Memory</button>
            <button className={tab === "background" ? "tab on" : "tab"} onClick={() => setTab("background")}>Background</button>
            <button className={tab === "media" ? "tab on" : "tab"} onClick={() => setTab("media")}>Media</button>
            <button className={tab === "history" ? "tab on" : "tab"} onClick={() => setTab("history")}>History</button>
            <button className={tab === "voice" ? "tab on" : "tab"} onClick={() => setTab("voice")}>Voice</button>
          </nav>
          <select className="mobile-threads" aria-label="Thread" value={active ?? ""} onChange={(e) => e.target.value === "__new" ? void create() : (setActive(e.target.value), setTab("chat"))}>
            {threads.map((t) => <option key={t.id} value={t.id}>{t.title}</option>)}
            <option value="__new">+ New thread</option>
          </select>
          <h1>{tab === "chat" ? current?.title ?? "Oni" : tab === "board" ? "Board" : tab === "memory" ? "Memory review" : tab === "background" ? "Brief & automations" : tab === "history" ? "History" : tab === "voice" ? "Voice" : "Media Library"}</h1>
          <Usage health={health} />
        </header>
        {tab === "voice" ? <Voice api={api} /> : tab === "history" ? <History api={api} /> : tab === "media" ? <Media api={api} /> : tab === "board" ? <Board api={api} /> : tab === "memory" ? <Memory api={api} /> : tab === "background" ? <Background api={api} /> : current ? <Chat key={current.id} api={api} threadId={current.id} running={!!current.running} /> : <p className="empty">{health ? <>Create a thread to start.<br /><button className="primary" onClick={() => void create()}>New thread</button></> : "Start the backend with `oni-server`."}</p>}
      </main>
    </div>
  );
}
