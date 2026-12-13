import { useEffect, useRef, useState } from "react";
import type { useChat } from "../useChat";
import { ItemView } from "./ItemView";

/** The detailed chat (tool calls, results, approvals), for the History tab. Shares its state with the split view. */
export function Chat({ chat }: { chat: ReturnType<typeof useChat> }) {
  const { view, error, send, stop, answer } = chat;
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
        {view.items.length === 0 && <p className="empty">Nothing here yet. Start a conversation from the home screen.</p>}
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
