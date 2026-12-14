// Panel C's transcript, Claude Code style: `>` for Mohit, one line per tool call with a `⎿` result line, collapsed
// thinking, approvals inline, Oni's replies as plain markdown. Full input/output opens on click.
import { memo, useEffect, useState } from "react";
import { ChevronRight, CornerDownRight, ExternalLink, FileText, Loader2 } from "lucide-react";
import type { OnstageEntry } from "@/lib/api";
import { gatePayload } from "@/lib/api";
import { peek, shortTool, streamApi, type ConversationTurn, type StreamApproval, type StreamMessage } from "@/lib/stream";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { Markdown } from "@/components/chat/Markdown";
import { JsonBlock } from "@/components/history/JsonBlock";
import { OnstageEntryCard } from "@/components/history/OnstageEntryCard";
import { StageRunLoader } from "@/components/history/StageRunLoader";
import { TextBlock } from "@/components/history/TextBlock";
import { cn } from "@/lib/utils";
import type { LiveStep, LiveTurn, StepStatus } from "./model";
import { SpaceChip } from "./SpaceChip";

const VAULT_HINT = "/Documents/OniVault/";
const FILE_TOOLS = new Set(["Write", "Edit", "MultiEdit", "Read", "NotebookEdit"]);

export interface ToolStep {
  kind: "tool"; id: string; name: string; input: unknown; agent: string | null; status: StepStatus; preview: string | null;
  stageRunId?: string | null; onstage?: OnstageEntry | null;
}
type Step = ToolStep | Exclude<LiveStep, { kind: "tool" }>;

// ---- finished turns: loaded once from the trace store, then cached for the session ----------------------------------
const turnCache = new Map<string, Promise<ConversationTurn | null>>();
function loadTurn(turnId: string): Promise<ConversationTurn | null> {
  let p = turnCache.get(turnId);
  if (!p) { p = streamApi.turn(turnId).catch(() => null); turnCache.set(turnId, p); }
  return p;
}

function stepsFromTrace(turn: ConversationTurn): Step[] {
  const out: Step[] = [];
  for (const e of turn.events) {
    if (e.kind === "tool") {
      out.push({ kind: "tool", id: e.id, name: e.name, input: e.input, agent: e.agent && e.agent !== "oni" ? e.agent : null,
                 status: e.status === "pending" ? "pending" : e.status === "ok" ? "ok" : "error", preview: e.output ?? e.error ?? null,
                 stageRunId: e.stage_run_id ?? null, onstage: e.onstage_entry ?? null });
    } else if (e.kind === "assistant") {
      if (e.status === "error") out.push({ kind: "note", tone: "error", text: e.error ?? "error" });
      else if (e.text) out.push({ kind: "text", text: e.text, agent: e.agent && e.agent !== "oni" ? e.agent : null });
    } else if (e.kind === "context") {
      const warn = e.label.startsWith("Turn tainted");
      out.push({ kind: "note", tone: warn ? "warn" : "info", text: warn ? `tainted: ${e.content}` : `${e.label}${e.content ? `: ${e.content.split("\n")[0]}` : ""}` });
    }
  }
  return out;
}

const STAGE = /\brun-[\w-]+/;
function withStage(s: LiveStep): Step {
  if (s.kind !== "tool") return s;
  const name = shortTool(s.name);
  const m = (name.startsWith("backstage") || name.startsWith("iphone")) && s.preview ? s.preview.match(STAGE) : null;
  return { ...s, stageRunId: m ? m[0] : null };
}

/** The final answer also arrives as a text step; the reply is shown on its own, so that step is dropped. */
const notReply = (reply: string | undefined) => (s: Step) => !(s.kind === "text" && reply && s.text.trim() === reply.trim());

// ---- one tool call ---------------------------------------------------------------------------------------------------
function Dot({ status }: { status: StepStatus }) {
  if (status === "pending") return <Loader2 className="mt-[3px] size-3 shrink-0 animate-spin text-accent-signal" aria-label="running" />;
  return <span aria-label={status} className={cn("mt-[5px] inline-block size-2 shrink-0 rounded-full", status === "ok" ? "bg-emerald-400" : "bg-rust")} />;
}

function fileLink(path: string): string {
  const at = path.indexOf(VAULT_HINT);
  return at >= 0 ? `obsidian://open?path=${encodeURIComponent(path)}` : `file://${encodeURI(path)}`;
}

function Diff({ input }: { input: Record<string, unknown> }) {
  const edits: { old_string?: string; new_string?: string }[] = Array.isArray(input.edits) ? (input.edits as never[]) : [input as never];
  return (
    <div className="flex flex-col gap-1 font-mono text-[0.7rem] leading-relaxed">
      {edits.slice(0, 6).map((e, i) => (
        <div key={i} className="overflow-x-auto rounded border border-graphite/30 bg-background/40 p-1.5">
          {String(e.old_string ?? "").split("\n").slice(0, 12).map((l, j) => <div key={`o${j}`} className="whitespace-pre text-rust">- {l}</div>)}
          {String(e.new_string ?? "").split("\n").slice(0, 12).map((l, j) => <div key={`n${j}`} className="whitespace-pre text-emerald-400">+ {l}</div>)}
        </div>
      ))}
    </div>
  );
}

export const ToolLine = memo(function ToolLine({ step }: { step: ToolStep }) {
  const [open, setOpen] = useState(false);
  const [stageOpen, setStageOpen] = useState(true);
  const name = shortTool(step.name);
  const input = (step.input ?? {}) as Record<string, unknown>;
  const path = FILE_TOOLS.has(step.name) && typeof input.file_path === "string" ? input.file_path : null;
  const firstLine = (step.preview ?? "").trim().split("\n")[0];
  return (
    <div className={cn("flex flex-col", step.agent && "ml-5 border-l border-graphite/30 pl-2")} data-testid="tool-line">
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open}
              className="group flex min-w-0 items-start gap-2 text-left font-mono text-[0.76rem] leading-5 hover:bg-graphite/10">
        <Dot status={step.status} />
        <span className="min-w-0 truncate">
          {step.agent && <span className="text-muted-foreground">{step.agent} › </span>}
          <span className="font-semibold text-foreground">{name}</span>
          <span className="text-muted-foreground">({peek(step.input)})</span>
        </span>
        <ChevronRight className={cn("ml-auto mt-1 size-3 shrink-0 text-muted-foreground opacity-0 transition group-hover:opacity-100", open && "rotate-90 opacity-100")} />
      </button>
      {(firstLine || step.status === "pending") && (
        <div className="flex min-w-0 gap-1.5 pl-[3px] font-mono text-[0.72rem] leading-5 text-muted-foreground">
          <span aria-hidden>⎿</span>
          <span className={cn("min-w-0 truncate", step.status === "error" && "text-rust")}>{step.status === "pending" && !firstLine ? "running…" : firstLine}</span>
        </div>
      )}
      {path && (
        <div className="flex gap-2 pl-5 font-mono text-[0.7rem]">
          <a href={fileLink(path)} className="inline-flex items-center gap-1 text-accent-signal hover:underline" title={path}><FileText className="size-3" />open</a>
          <button type="button" className="text-muted-foreground hover:text-foreground" onClick={() => void navigator.clipboard?.writeText(path)}>copy path</button>
        </div>
      )}
      {open && (
        <div className="my-1 ml-5 flex flex-col gap-2 rounded-md border border-graphite/30 bg-card/40 p-2">
          {(step.name === "Edit" || step.name === "MultiEdit") ? <Diff input={input} /> : <JsonBlock value={step.input} label="Input" />}
          <TextBlock text={step.preview ?? ""} label="Output" emptyLabel={step.status === "pending" ? "(still running)" : "(no output recorded)"} />
        </div>
      )}
      {step.stageRunId && (
        <div className="ml-5 mt-1">
          <button type="button" onClick={() => setStageOpen((o) => !o)} className="inline-flex items-center gap-1 font-mono text-[0.7rem] text-accent-signal">
            <ChevronRight className={cn("size-3 transition", stageOpen && "rotate-90")} /> Stage run {step.stageRunId}
          </button>
          {stageOpen && <div className="mt-1"><StageRunLoader runId={step.stageRunId} /></div>}
        </div>
      )}
      {step.onstage && <div className="ml-5 mt-1"><OnstageEntryCard entry={step.onstage} /></div>}
    </div>
  );
});

function Thinking({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="flex flex-col">
      <button type="button" onClick={() => setOpen((o) => !o)} className="flex items-center gap-1.5 text-left font-mono text-[0.74rem] italic text-muted-foreground hover:text-foreground">
        <span aria-hidden>✻</span> Thinking {open ? "" : "…"}
      </button>
      {open && <div className="ml-4 whitespace-pre-wrap text-[0.74rem] italic text-muted-foreground">{text}</div>}
    </div>
  );
}

function StepView({ step }: { step: Step }) {
  if (step.kind === "tool") return <ToolLine step={step} />;
  if (step.kind === "thinking") return <Thinking text={step.text} />;
  if (step.kind === "text") {
    return <div className={cn("text-[0.8rem] text-foreground/85", step.agent && "ml-5 border-l border-graphite/30 pl-2")}><Markdown>{step.text}</Markdown></div>;
  }
  return (
    <div className={cn("font-mono text-[0.72rem]", step.tone === "warn" ? "text-amber-400" : step.tone === "error" ? "text-rust" : "text-muted-foreground")}>
      {step.tone === "warn" ? "⚠ " : step.tone === "error" ? "✗ " : "· "}{step.text}
    </div>
  );
}

// ---- a user message, its turn, and the inline approvals --------------------------------------------------------------
export function TurnSteps({ message, live, reply, approvals, onAnswer, onStop }: {
  message: StreamMessage; live: LiveTurn | undefined; reply: StreamMessage | undefined;
  approvals: StreamApproval[]; onAnswer: (id: string, approved: boolean) => void; onStop?: () => void;
}) {
  const [traced, setTraced] = useState<Step[] | null>(null);
  const turnId = message.turn_id ?? live?.turnId ?? null;
  const hasLive = !!live && live.steps.length > 0;
  useEffect(() => {
    if (!turnId || live?.status === "running" || live?.status === "queued") return;
    let dead = false;
    void loadTurn(turnId).then((t) => { if (!dead && t) setTraced(stepsFromTrace(t)); });
    return () => { dead = true; };
  }, [turnId, hasLive, live?.status]);

  const steps = (traced ?? (hasLive ? live!.steps.map(withStage) : [])).filter(notReply(reply?.content));
  const status = live?.status;
  return (
    <div className="flex flex-col gap-0.5 pl-3">
      {status === "queued" && <div className="font-mono text-[0.72rem] text-muted-foreground">⧗ queued behind the running turn in this Space</div>}
      {steps.map((s, i) => <StepView key={s.kind === "tool" ? s.id : `${s.kind}-${i}`} step={s} />)}
      {approvals.map((a) => (
        <div key={a.id} className="my-1 max-w-xl" data-testid="inline-approval">
          {a.taint_only && <div className="mb-1 font-mono text-[0.7rem] text-amber-400">asks only because this Space is tainted: Untaint above releases it</div>}
          <InterruptGate payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })}
                         onApprove={() => onAnswer(a.id, true)} onDecline={() => onAnswer(a.id, false)} />
        </div>
      ))}
      {status === "running" && approvals.length === 0 && (
        <div className="flex items-center gap-1.5 font-mono text-[0.72rem] text-accent-signal">
          <Loader2 className="size-3 animate-spin" /> working…
          {onStop && <button type="button" onClick={onStop} className="text-muted-foreground hover:text-rust">stop</button>}
        </div>
      )}
    </div>
  );
}

export function UserLine({ message, onChip, locked, showChip }: {
  message: StreamMessage; onChip: (space: string) => void; locked: boolean; showChip: boolean;
}) {
  return (
    <div className="group flex items-start gap-2 pt-3" data-testid="user-line" data-message-id={message.id}>
      <span className="mt-[1px] select-none font-mono text-sm text-accent-signal" aria-hidden>&gt;</span>
      <div className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[0.86rem] text-foreground">{message.content}</div>
      <div className="flex shrink-0 items-center gap-1.5">
        {message.channel && message.channel !== "dashboard" && <span className="rounded bg-graphite/20 px-1 font-mono text-[0.6rem] uppercase text-muted-foreground">{message.channel}</span>}
        {showChip && <SpaceChip value={message.space} onChange={onChip} locked={locked} />}
      </div>
    </div>
  );
}

export function ReplyBlock({ message, quote }: { message: StreamMessage; quote: StreamMessage | null }) {
  return (
    <div className="flex flex-col gap-1 pl-3 pt-1" data-testid="reply">
      {quote && (
        <div className="flex items-center gap-1 font-mono text-[0.7rem] text-muted-foreground">
          <CornerDownRight className="size-3" /> re: {quote.content.slice(0, 90)}{quote.content.length > 90 ? "…" : ""}
        </div>
      )}
      <div className="flex gap-2">
        <span className="mt-[3px] inline-block size-2 shrink-0 rounded-full bg-paper/70" aria-hidden />
        <Markdown className="min-w-0 text-[0.86rem] leading-relaxed">{message.content}</Markdown>
      </div>
    </div>
  );
}

export function ObsidianLink({ path, label }: { path: string; label: string }) {
  return <a href={`obsidian://open?vault=OniVault&file=${encodeURIComponent(path.replace(/\.md$/, ""))}`} className="inline-flex items-center gap-1 text-accent-signal hover:underline"><ExternalLink className="size-3" />{label}</a>;
}
