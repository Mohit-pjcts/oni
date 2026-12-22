import type { Conversation } from "@elevenlabs/client";
import { useCallback, useEffect, useRef, useState } from "react";
import type { OniApi } from "./api";
import { CHECK_EVERY_MS, LOW_CREDITS_NOTE, shouldWarn, WARN_GRACE_MS } from "./voice";

export interface VoiceLine { id: number; who: "you" | "oni"; text: string }
export type VoicePhase = "idle" | "connecting" | "live";
export interface VoiceControls { phase: VoicePhase; speaking: boolean; credits: number | null; start: () => void; stop: () => void }

/** Realtime voice: ElevenLabs' fast agent talks; real work goes to Oni through the `ask_oni` client tool (loopback). */
export function useVoice(api: OniApi) {
  const [phase, setPhase] = useState<VoicePhase>("idle");
  const [speaking, setSpeaking] = useState(false);
  const [lines, setLines] = useState<VoiceLine[]>([]);
  const [credits, setCredits] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const conv = useRef<Conversation | null>(null);
  const warned = useRef(false);
  const seq = useRef(0);
  const push = (who: VoiceLine["who"], text: string) => setLines((l) => [...l, { id: seq.current++, who, text }]);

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
          setError("Voice credits are nearly used up; ending the call.");
          setTimeout(() => { void conv.current?.endSession(); }, WARN_GRACE_MS);
        }
      } catch { /* a missed check is retried on the next tick */ }
    }, CHECK_EVERY_MS);
    return () => clearInterval(id);
  }, [phase, api]);

  const start = useCallback(async () => {
    warned.current = false;
    setError(null); setLines([]); setPhase("connecting");
    try {
      // The voice library is as large as the rest of the page: it is fetched when Talk is pressed, beside the session.
      const [{ Conversation }, s] = await Promise.all([import("@elevenlabs/client"), api.voiceSession()]);
      setCredits(s.credits_left);
      conv.current = await Conversation.startSession({
        signedUrl: s.signed_url,
        clientTools: {
          // Runs here in the browser, so the request goes to this Mac's loopback backend, never a public URL.
          ask_oni: async ({ request }: { request: string }) => {
            try { return (await api.voiceAsk(request)).text; } catch (e) { return `That failed: ${(e as Error).message}`; }
          },
        },
        onMessage: ({ role, message }: { role: string; message: string }) => push(role === "user" ? "you" : "oni", message),
        onModeChange: ({ mode }: { mode: string }) => setSpeaking(mode === "speaking"),
        onDisconnect: () => { setPhase("idle"); setSpeaking(false); conv.current = null; },
        onError: (m: string) => setError(String(m)),
      } as never);
      setPhase("live");
    } catch (e) {
      setError((e as Error).message); setPhase("idle");
    }
  }, [api]);

  const stop = useCallback(async () => {
    await conv.current?.endSession(); conv.current = null; setPhase("idle"); setSpeaking(false);
  }, []);

  const clear = useCallback(() => { setLines([]); setError(null); }, []);

  return { phase, speaking, lines, credits, error, start, stop, clear };
}
