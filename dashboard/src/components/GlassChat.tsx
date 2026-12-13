import { useEffect, useRef } from "react";
import type { PendingApproval } from "../api";
import type { Item } from "../timeline";
import { Markdown } from "./chat/Markdown";
import { Composer, type VoiceControls } from "./Composer";

export interface Bubble { id: string; who: "you" | "oni"; text: string; error?: boolean }

/** Only what was said: your messages and Oni's replies. Tool calls, thinking and results live in the graphs and History. */
export const bubblesFrom = (items: Item[]): Bubble[] =>
  items.flatMap((i): Bubble[] =>
    i.kind === "user" ? [{ id: i.id, who: "you", text: i.text }]
    : i.kind === "assistant" ? [{ id: i.id, who: "oni", text: i.text }]
    : i.kind === "error" ? [{ id: i.id, who: "oni", text: i.message, error: true }]
    : []);

const clip = (v: unknown, n = 360) => { const s = typeof v === "string" ? v : JSON.stringify(v, null, 1) ?? ""; return s.length > n ? s.slice(0, n) + "…" : s; };

/** Pane C: liquid-glass bubbles (you on the right, Oni on the left), one approval card when Oni needs a click, and the box. */
export function GlassChat({ bubbles, running, tainted, approvals, notice, onSend, onStop, onAnswer, voice }: {
  bubbles: Bubble[]; running: boolean; tainted: boolean; approvals: PendingApproval[]; notice: string | null;
  onSend: (text: string) => void; onStop: () => void; onAnswer: (id: string, ok: boolean) => void; voice: VoiceControls;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "end", behavior: "smooth" }); }, [bubbles.length, running, approvals.length]);
  const pending = approvals[0];
  const lastIsOni = bubbles.length > 0 && bubbles[bubbles.length - 1].who === "oni";

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="chat-pane">
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-2 pt-4" role="log" aria-live="polite">
        <div className="flex flex-col gap-3">
          {bubbles.length === 0 && <p className="mt-6 text-center text-sm text-white/55">Say something, or press the mic.</p>}
          {bubbles.map((b) => (
            <div key={b.id} className={`glass-bubble ${b.who === "you" ? "me" : "oni"} ${b.error ? "err" : ""} animate-in fade-in slide-in-from-bottom-1 duration-300`}>
              {b.who === "oni" && !b.error ? <Markdown className="text-[14.5px] leading-[1.6] text-inherit">{b.text}</Markdown> : b.text}
            </div>
          ))}
          {running && !pending && (!lastIsOni || bubbles.length === 0) && <div className="glass-bubble oni typing" aria-label="Oni is working"><i /><i /><i /></div>}
          <div ref={end} />
        </div>
      </div>
      <div className="flex flex-col gap-2 px-3 pb-3 pt-1">
        {notice && <div className="rounded-xl border border-alarm/50 bg-alarm/15 px-3 py-1.5 text-xs text-white/85">{notice}</div>}
        {tainted && <div className="self-start rounded-full border border-signal/60 bg-signal/15 px-2.5 py-0.5 font-mono text-[0.62rem] text-signal">tainted turn: sends and spends will ask</div>}
        {pending && (
          <div className="glass-approval animate-in fade-in slide-in-from-bottom-2 duration-300" role="alertdialog" aria-label="Approval needed">
            <div className="text-sm font-semibold text-white">Oni wants to run {pending.tool.replace(/^mcp__oni__/, "")}</div>
            {pending.reason && <div className="mt-0.5 text-xs text-white/75">{pending.reason}</div>}
            <pre className="mt-2 max-h-28 overflow-auto rounded-lg bg-black/35 p-2 font-mono text-[0.7rem] leading-snug text-white/85 whitespace-pre-wrap">{clip(pending.input)}</pre>
            <div className="mt-2.5 flex gap-2">
              <button type="button" className="glass-btn primary" onClick={() => onAnswer(pending.id, true)}>Approve</button>
              <button type="button" className="glass-btn" onClick={() => onAnswer(pending.id, false)}>Decline</button>
            </div>
          </div>
        )}
        <Composer onSend={onSend} onStop={onStop} running={running} voice={voice} />
      </div>
    </div>
  );
}
