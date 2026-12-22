// The conversation as it reads on the map: your message as a heading, what Oni did as numbered steps in plain words, then the
// answer. The numbers are the same ones the map shows, so every line has a place. Full input and output open on click.
import { memo, useEffect, useMemo, useState, type ReactNode } from "react";
import type { OnstageEntry } from "@/lib/api";
import { gatePayload } from "@/lib/api";
import { shortTool, streamApi, type ConversationTurn, type StreamApproval, type StreamMessage } from "@/lib/stream";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { Markdown } from "@/components/chat/Markdown";
import { OnstageEntryCard } from "@/components/history/OnstageEntryCard";
import { StageRunLoader } from "@/components/history/StageRunLoader";
import { mapLink, placeOf } from "@/components/map/link";
import type { LiveStep, LiveTurn, StepStatus } from "./model";
import { clip, say, taskTitle, untrusted, unwrap } from "./say";
import { SpaceChip } from "./SpaceChip";

const VAULT_HINT = "/Documents/OniVault/";
const FILE_TOOLS = new Set(["Write", "Edit", "MultiEdit", "Read", "NotebookEdit"]);
/** A finished turn shows this many steps; the rest fold behind one line. */
const SHOWN = 3;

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

// ---- one step --------------------------------------------------------------------------------------------------------
function fileLink(path: string): string {
  return path.includes(VAULT_HINT) ? `obsidian://open?path=${encodeURIComponent(path)}` : `file://${encodeURI(path)}`;
}

function Diff({ input }: { input: Record<string, unknown> }) {
  const edits: { old_string?: string; new_string?: string }[] = Array.isArray(input.edits) ? (input.edits as never[]) : [input as never];
  const lines = (text: unknown, sign: string, cls: string) => String(text ?? "").split("\n").slice(0, 12).map((l, j) => <div key={sign + j} className={cls}>{sign} {l}</div>);
  return <>{edits.slice(0, 6).map((e, i) => <pre key={i} className="step-output">{lines(e.old_string, "−", "is-removed")}{lines(e.new_string, "+", "is-added")}</pre>)}</>;
}

/** Everything the call was given and gave back: names and values, not JSON. */
function Detail({ step }: { step: ToolStep }) {
  const input = (step.input && typeof step.input === "object" ? step.input : {}) as Record<string, unknown>;
  const path = FILE_TOOLS.has(step.name) && typeof input.file_path === "string" ? input.file_path : null;
  const edit = step.name === "Edit" || step.name === "MultiEdit";
  const output = unwrap(step.preview);
  return (
    <div className="step-detail">
      <dl>
        <div><dt>Tool</dt><dd><code>{shortTool(step.name)}</code>{step.agent && " used by the researcher"}</dd></div>
        {Object.entries(input).filter(([k]) => !(edit && /_string$|^edits$/.test(k))).map(([k, v]) => <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{typeof v === "string" ? v : JSON.stringify(v)}</dd></div>)}
      </dl>
      {edit && <Diff input={input} />}
      <pre className="step-output">{output || (step.status === "pending" ? "Still running" : "Nothing was recorded")}</pre>
      {path && (
        <div className="step-links"><a href={fileLink(path)}>Open the file</a><button type="button" onClick={() => void navigator.clipboard?.writeText(path)}>Copy its path</button></div>
      )}
      {step.stageRunId && <StageRunLoader runId={step.stageRunId} />}
      {step.onstage && <OnstageEntryCard entry={step.onstage} />}
    </div>
  );
}

export const ToolLine = memo(function ToolLine({ step, n, stop }: { step: ToolStep; n: number; stop: string }) {
  const [open, setOpen] = useState(false);
  const { text, gist } = say(step);
  return (
    <li className="step" data-testid="tool-line" data-status={step.status} onMouseEnter={() => mapLink.light(stop)} onMouseLeave={() => mapLink.light(null)}>
      <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} onFocus={(e) => { if (e.currentTarget.matches(":focus-visible")) mapLink.light(stop); }} onBlur={() => mapLink.light(null)}>
        <i className="step-mark" data-stop={stop} aria-hidden>{n}</i>
        <span>{text}{gist && <em>{step.status === "error" ? ": " : ", "}{gist}</em>}{step.status === "pending" && <span className="sr-only"> (running)</span>}</span>
      </button>
      {open && <Detail step={step} />}
    </li>
  );
});

function Fold({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return <div className="fold"><button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}>{open ? `Hide ${label}` : `Show ${label}`}</button>{open && children}</div>;
}

function Note({ step }: { step: Extract<Step, { kind: "note" }> }) {
  if (step.tone === "warn") return <p className="turn-note is-caution">Oni read {untrusted(step.text)}, so it is being careful from here.</p>;
  if (step.tone === "error") return <p className="turn-note is-error" role="alert"><strong>This didn't finish.</strong> {step.text.replace(/`/g, "")}</p>;
  return <p className="turn-note">{step.text}</p>;
}

// ---- a user message, its turn, and the inline approvals --------------------------------------------------------------
/** A name for a recipient, only from this turn's own Contacts lookup: never from anything a stranger could have written. */
function whoIs(steps: Step[], recipient: unknown): string | null {
  if (typeof recipient !== "string") return null;
  for (const s of steps) if (s.kind === "tool" && shortTool(s.name) === "contacts_search") {
    const row = unwrap(s.preview).split("\n").map((l) => l.split(" | ").map((c) => c.trim())).find((c) => c.slice(1).includes(recipient));
    if (row) return row[0];
  }
  return null;
}

export function TurnSteps({ message, live, reply, approvals, onAnswer, onStop }: {
  message: StreamMessage; live: LiveTurn | undefined; reply: StreamMessage | undefined;
  approvals: StreamApproval[]; onAnswer: (id: string, approved: boolean) => void; onStop?: () => void;
}) {
  const [traced, setTraced] = useState<Step[] | null>(null);
  const [all, setAll] = useState(false);
  const turnId = message.turn_id ?? live?.turnId ?? null;
  const hasLive = !!live && live.steps.length > 0;
  const status = live?.status, running = status === "running";
  useEffect(() => {
    if (!turnId || running || status === "queued") return;
    let dead = false;
    void loadTurn(turnId).then((t) => { if (!dead && t) setTraced(stepsFromTrace(t)); });
    return () => { dead = true; };
  }, [turnId, hasLive, running, status]);

  const steps = useMemo(() => (traced ?? (hasLive ? live!.steps.map(withStage) : [])).filter(notReply(reply?.content)), [traced, hasLive, live, reply?.content]);
  const tools = useMemo(() => steps.filter((s): s is ToolStep => s.kind === "tool"), [steps]);
  const stopOf = (id: string) => `${message.id}:${id}`;
  useEffect(() => {
    mapLink.publish({ id: message.id, running, stops: tools.map((s, i) => ({ key: `${message.id}:${s.id}`, n: i + 1, status: s.status, place: placeOf(s.name, s.input, unwrap(s.preview), s.agent) })) });
  }, [message.id, running, tools]);

  // While Oni works, its latest steps matter; afterwards, the first few say what it looked at.
  const hidden = all || tools.length <= SHOWN + 1 ? new Set<string>() : new Set((running ? tools.slice(0, -SHOWN - 1) : tools.slice(SHOWN)).map((s) => s.id));
  const thoughts = steps.flatMap((s) => (s.kind === "thinking" ? [s.text] : []));
  const last = steps[steps.length - 1];
  const more = hidden.size > 0 && <li key="more" className="step-more"><button type="button" onClick={() => setAll(true)}>{hidden.size} {running ? "earlier" : "more"} {hidden.size === 1 ? "step" : "steps"}</button></li>;

  // Runs of steps become one numbered list; what Oni says between them stays between them.
  const blocks: ReactNode[] = [];
  let list: ReactNode[] = running && more ? [more] : [];
  const flush = () => { if (list.length) { blocks.push(<ol key={`l${blocks.length}`} className="steps">{list}</ol>); list = []; } };
  steps.forEach((s, i) => {
    if (s.kind === "tool") { if (!hidden.has(s.id)) list.push(<ToolLine key={s.id} step={s} n={tools.indexOf(s) + 1} stop={stopOf(s.id)} />); return; }
    if (s.kind === "thinking") return;
    if (!running && more && hidden.size) { list.push(more); }
    flush();
    blocks.push(s.kind === "text" ? <Markdown key={i} className="prose">{s.text}</Markdown> : <Note key={i} step={s} />);
  });
  if (!running && more && !blocks.length) list.push(more);
  flush();

  return (
    <div className="turn">
      {status === "queued" && <p className="turn-note">Waiting for the message before it in this Space.</p>}
      {blocks}
      {approvals.map((a) => (
        <div key={a.id} data-testid="inline-approval" data-gate={message.id}>
          <InterruptGate payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })} taintOnly={a.taint_only} who={whoIs(steps, (a.input as Record<string, unknown> | null)?.recipient)}
                         onApprove={() => onAnswer(a.id, true)} onDecline={() => onAnswer(a.id, false)} />
        </div>
      ))}
      {running && approvals.length === 0 && (
        <p className="turn-status" role="status">
          {last?.kind === "tool" && last.status === "pending" ? "Working" : last?.kind === "thinking" || !last ? "Thinking" : "Working"}
          {onStop && <button type="button" onClick={onStop}>Stop</button>}
        </p>
      )}
      {!running && thoughts.length > 0 && <Fold label="Oni's reasoning"><p className="turn-thought">{thoughts.join("\n\n")}</p></Fold>}
    </div>
  );
}

const CHANNEL: Record<string, string> = { phone: "from your phone", talk: "spoken", cli: "from the terminal" };
const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

export function UserLine({ message, onChip, locked, showChip }: {
  message: StreamMessage; onChip: (space: string) => void; locked: boolean; showChip: boolean;
}) {
  const [full, setFull] = useState(false);
  const task = message.channel === "scheduled", title = task ? taskTitle(message.content) : message.content;
  const cut = task && title !== message.content.replace(/^⏰\s*/, "").trim();
  return (
    <div className="ask" data-testid="user-line" data-message-id={message.id}>
      <div className="ask-meta">
        <time dateTime={new Date(message.created_at * 1000).toISOString()}>{clock(message.created_at)}</time>
        {showChip && <SpaceChip value={message.space} onChange={onChip} locked={locked} />}
        {task ? <span>scheduled task</span> : message.channel && CHANNEL[message.channel] && <span>{CHANNEL[message.channel]}</span>}
        {cut && <button type="button" aria-expanded={full} onClick={() => setFull((f) => !f)}>{full ? "Hide instructions" : "Instructions"}</button>}
      </div>
      <p className="ask-text" data-long={title.length > 220 || undefined}>{title}</p>
      {full && <p className="ask-full">{message.content.replace(/^⏰\s*/, "")}</p>}
    </div>
  );
}

export function ReplyBlock({ message, quote }: { message: StreamMessage; quote: StreamMessage | null }) {
  return (
    <div className="answer" data-testid="reply">
      {quote && <p className="answer-quote">Answering “{clip(quote.channel === "scheduled" ? taskTitle(quote.content) : quote.content, 80)}”</p>}
      <Markdown className="prose">{message.content}</Markdown>
    </div>
  );
}
