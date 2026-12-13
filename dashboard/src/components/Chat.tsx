import { useEffect, useRef, useState } from "react";
import type { OniApi } from "../api";
import { useChat } from "../useChat";
import { ItemView } from "./ItemView";

export function Chat({ api, threadId, running }: { api: OniApi; threadId: string; running: boolean }) {
  const { view, error, send, stop, answer } = useChat(api, threadId, running);
  const [draft, setDraft] = useState("");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [view.items.length, view.running]);  // braces: an effect must return a cleanup function or nothing

  const submit = () => {
    if (!draft.trim() || view.running) return;
    const text = draft;
    setDraft("");
    void send(text);
  };

  return (
    <section className="chat">
      <div className="timeline">
        {view.items.length === 0 && <p className="empty">Ask Oni anything. It can search your Vault, generate images with Codex, and more.</p>}
        {view.items.map((item) => <ItemView key={item.id} item={item} onAnswer={answer} />)}
        {view.running && <div className="working" aria-live="polite">Working…</div>}
        {error && <div className="banner error">{error}</div>}
        <div ref={end} />
      </div>
      <div className="composer">
        {view.tainted && <div className="tainted-pill">Tainted turn</div>}
        <textarea
          value={draft}
          placeholder="Message Oni"
          rows={2}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              submit();
            }
          }}
        />
        {view.running ? <button onClick={() => void stop()}>Stop</button> : <button className="primary" onClick={submit} disabled={!draft.trim()}>Send</button>}
      </div>
    </section>
  );
}
