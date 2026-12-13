import { Mic, Send, Square } from "lucide-react";
import { useRef, useState } from "react";
import type { VoicePhase } from "../useVoice";

export interface VoiceControls { phase: VoicePhase; speaking: boolean; credits: number | null; start: () => void; stop: () => void }

/** The one message box (home screen and split view): liquid-glass, with the mic that starts a voice conversation. */
export function Composer({ onSend, onStop, running, voice, placeholder = "Message Oni" }: {
  onSend: (text: string) => void; onStop: () => void; running: boolean; voice: VoiceControls; placeholder?: string;
}) {
  const [draft, setDraft] = useState("");
  const area = useRef<HTMLTextAreaElement>(null);

  const submit = () => {
    const text = draft.trim();
    if (!text || running) return;
    setDraft(""); if (area.current) area.current.style.height = "";
    onSend(text);
  };
  const live = voice.phase === "live", connecting = voice.phase === "connecting";

  return (
    <div className="glass-input">
      <textarea
        ref={area} value={draft} rows={1} placeholder={live ? (voice.speaking ? "Oni is speaking…" : "Listening…") : placeholder} disabled={live}
        aria-label="Message"
        onChange={(e) => { setDraft(e.target.value); e.target.style.height = "auto"; e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`; }}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } }}
      />
      <button
        type="button" className={`glass-btn ${live ? "live" : ""}`} disabled={connecting}
        aria-label={live ? "End voice conversation" : "Start voice conversation"} title={voice.credits != null ? `${voice.credits.toLocaleString()} voice credits left` : "Talk to Oni"}
        onClick={() => (live ? voice.stop() : voice.start())}
      >
        {live ? <Square className="size-3.5 fill-current" /> : <Mic className="size-4" />}
        {live ? "End" : connecting ? "…" : ""}
      </button>
      {running
        ? <button type="button" className="glass-btn" aria-label="Stop" onClick={onStop}><Square className="size-3.5 fill-current" /></button>
        : <button type="button" className="glass-btn primary" aria-label="Send" disabled={!draft.trim() || live} onClick={submit}><Send className="size-4" /></button>}
    </div>
  );
}
