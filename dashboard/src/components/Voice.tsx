import { useEffect, useRef, useState } from "react";
import { Conversation } from "@elevenlabs/client";
import type { OniApi } from "../api";
import { CHECK_EVERY_MS, LOW_CREDITS_NOTE, shouldWarn, WARN_GRACE_MS } from "../voice";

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
  const warned = useRef(false);

  useEffect(() => () => { void conv.current?.endSession(); }, []);

  // While a call is live, watch the balance. Below the floor: have the agent say so out loud, then end the call.
  useEffect(() => {
    if (phase !== "live") return;
    const id = setInterval(async () => {
      try {
        const c = await api.voiceCredits();
        setCredits(c.credits_left);
        if (shouldWarn(c, warned.current)) {
          warned.current = true;
          conv.current?.sendUserMessage(LOW_CREDITS_NOTE);
          setErr("Voice credits are nearly used up; ending the call.");
          setTimeout(() => { void conv.current?.endSession(); }, WARN_GRACE_MS);
        }
      } catch { /* a missed check is retried on the next tick */ }
    }, CHECK_EVERY_MS);
    return () => clearInterval(id);
  }, [phase, api]);

  const start = async () => {
    warned.current = false;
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
        {credits != null && <small className="muted">{credits.toLocaleString()} credits left</small>}
      </div>
      <ul className="facts">
        {lines.map((l, i) => <li key={i} className="card"><small>{l.who}</small><p>{l.text}</p></li>)}
      </ul>
    </div>
  );
}
