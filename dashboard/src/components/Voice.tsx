import { useEffect, useRef, useState } from "react";
import { Conversation } from "@elevenlabs/client";
import type { OniApi } from "../api";

type Line = { who: "you" | "oni"; text: string };
type Phase = "idle" | "connecting" | "live";

/** Realtime voice: ElevenLabs' fast agent talks; real work goes to Oni via the `ask_oni` client tool (loopback). */
export function Voice({ api }: { api: OniApi }) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [speaking, setSpeaking] = useState(false);
  const [lines, setLines] = useState<Line[]>([]);
  const [credits, setCredits] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const conv = useRef<Conversation | null>(null);

  useEffect(() => () => { void conv.current?.endSession(); }, []);

  const start = async () => {
    setErr(null); setLines([]); setPhase("connecting");
    try {
      const s = await api.voiceSession();
      setCredits(s.credits_left);
      conv.current = await Conversation.startSession({
        signedUrl: s.signed_url,
        clientTools: {
          // Runs here in the browser, so the request goes to this Mac's loopback backend, never a public URL.
          ask_oni: async ({ request }: { request: string }) => {
            setLines((l) => [...l, { who: "you", text: `→ Oni: ${request}` }]);
            try { return (await api.voiceAsk(request)).text; } catch (e) { return `That failed: ${(e as Error).message}`; }
          },
        },
        onMessage: ({ role, message }: { role: string; message: string }) =>
          setLines((l) => [...l, { who: role === "user" ? "you" : "oni", text: message }]),
        onModeChange: ({ mode }: { mode: string }) => setSpeaking(mode === "speaking"),
        onDisconnect: () => { setPhase("idle"); setSpeaking(false); conv.current = null; },
        onError: (m: string) => setErr(String(m)),
      } as any);
      setPhase("live");
    } catch (e) {
      setErr((e as Error).message); setPhase("idle");
    }
  };

  const stop = async () => { await conv.current?.endSession(); conv.current = null; setPhase("idle"); setSpeaking(false); };

  return (
    <div className="voice">
      {err && <div className="banner error">{err}</div>}
      <p className="muted">Talk to Oni. A fast voice agent answers instantly; anything real (your notes, calendar, actions) is handed to Oni and lands in the "Voice" thread, visible in History. Actions that need approval still wait for a click on screen. Uses your ElevenLabs credits (never overage). Your browser will ask for the microphone.</p>
      <div className="row">
        {phase === "idle" && <button className="primary" onClick={() => void start()}>Start talking</button>}
        {phase === "connecting" && <button disabled>Connecting…</button>}
        {phase === "live" && <button onClick={() => void stop()}>End conversation</button>}
        {phase === "live" && <span className={`flag ${speaking ? "ok" : ""}`}>{speaking ? "Oni is speaking" : "listening"}</span>}
        {credits != null && <small className="muted">{credits.toLocaleString()} credits left at start</small>}
      </div>
      <ul className="facts">
        {lines.map((l, i) => <li key={i} className="card"><small>{l.who}</small><p>{l.text}</p></li>)}
      </ul>
    </div>
  );
}
