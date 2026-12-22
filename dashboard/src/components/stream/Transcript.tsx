// The conversation as it reads on the map: your message as a heading, what Oni did as numbered steps in plain words, then the
// answer. The numbers are the same ones the map shows, so every line has a place. Full input and output open on click.
import { lazy, memo, Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import { ArrowLeftRight, CircleAlert, CirclePause } from "lucide-react";
import type { OnstageEntry } from "@/lib/api";
import { shortTool, streamApi, type ConversationTurn, type StreamApproval, type StreamMessage } from "@/lib/stream";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { Markdown } from "@/components/chat/Markdown";
import { plainError } from "@/components/ui/State";
import { mapLink, placeOf } from "@/components/map/link";
import { STOPPED, switched, type LiveStep, type LiveTurn, type Outgoing, type StepStatus } from "./model";
import { about, clip, say, taskTitle, untrusted, unwrap } from "./say";
import { SpaceChip } from "./SpaceChip";

// Only a step that worked on a screen needs these, and only once it is opened.
const StageRunLoader = lazy(() => import("@/components/history/StageRunLoader").then((m) => ({ default: m.StageRunLoader })));
const OnstageEntryCard = lazy(() => import("@/components/history/OnstageEntryCard").then((m) => ({ default: m.OnstageEntryCard })));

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
      if (e.status === "error") out.push(/^(stopped\.?|turn cancelled)$/i.test(e.error ?? "") ? { kind: "note", tone: "info", text: STOPPED } : { kind: "note", tone: "error", text: e.error ?? "error" });
      else if (e.text) out.push({ kind: "text", text: e.text, agent: e.agent && e.agent !== "oni" ? e.agent : null });
    } else if (e.kind === "context") {
      const warn = e.label.startsWith("Turn tainted"), swap = e.label === "Engine switched" && (e.content ?? "").match(/^\S+ to (\S+?): ?(.*)$/s);
      if (swap) { out.push({ kind: "note", tone: "info", text: switched(swap[1], swap[2]) }); continue; }
      if (e.label.startsWith("Approval requested")) continue;  // the step it held says what came of it
      if (e.label === "Approval answered") { out.push({ kind: "note", tone: "info", text: ({ approved: "You said yes.", declined: "You said no." } as Record<string, string>)[e.content ?? ""] ?? "Nobody answered in time, so it wasn't done." }); continue; }
      out.push({ kind: "note", tone: warn ? "warn" : "info", text: warn ? `tainted: ${e.content}` : `${e.label}${e.content ? `: ${e.content.split("\n")[0]}` : ""}` });
    }
  }
  return out;
}

/** What a turn has done so far, for joining one that is still running. Not cached: it is not finished. */
export async function traceSteps(turnId: string): Promise<LiveStep[] | null> {
  try { return stepsFromTrace(await streamApi.turn(turnId)) as LiveStep[]; } catch { return null; }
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

/** A value in words: "app: Numbers, goal: Export the bill". Only what is nested deeper stays as it was sent. */
export function inWords(v: unknown, depth = 0): string {
  if (typeof v !== "object" || v === null) return String(v ?? "none");
  if (depth > 1) return JSON.stringify(v);
  if (Array.isArray(v)) return v.map((x) => inWords(x, depth + 1)).join(v.some((x) => typeof x === "object") ? "\n" : ", ") || "none";
  return Object.entries(v).map(([k, x]) => `${k.replace(/_/g, " ")}: ${inWords(x, depth + 1)}`).join(", ");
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
        {Object.entries(input).filter(([k]) => !(edit && /_string$|^edits$/.test(k))).map(([k, v]) => <div key={k}><dt>{k.replace(/_/g, " ")}</dt><dd>{inWords(v)}</dd></div>)}
      </dl>
      {edit && <Diff input={input} />}
      <pre className="step-output">{output || (step.status === "pending" ? "Still running" : "Nothing was recorded")}</pre>
      {path && (
        <div className="step-links"><a className="link" href={fileLink(path)}>Open the file</a><button type="button" className="link" onClick={() => void navigator.clipboard?.writeText(path)}>Copy its path</button></div>
      )}
      {(step.stageRunId || step.onstage) && <Suspense fallback={null}>
        {step.stageRunId && <StageRunLoader runId={step.stageRunId} />}
        {step.onstage && <OnstageEntryCard entry={step.onstage} />}
      </Suspense>}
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
  return <div className="fold"><button type="button" className="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>{open ? `Hide ${label}` : `Show ${label}`}</button>{open && children}</div>;
}

/** How a turn ended when it did not end well. It stays with the message, today and after a reload. */
function Ended({ icon, title, children }: { icon: "bad" | "pause"; title: string; children?: ReactNode }) {
  const Icon = icon === "bad" ? CircleAlert : CirclePause;
  return <p className="ended" data-tone={icon} data-testid="ended"><Icon aria-hidden /><span><strong>{title}</strong> {children}</span></p>;
}
const ENDINGS: Record<string, { icon: "bad" | "pause"; title: string; text?: string }> = {
  failed: { icon: "bad", title: "This didn't finish.", text: "What went wrong wasn't recorded. Ask again to retry." },
  interrupted: { icon: "bad", title: "This was cut off.", text: "Oni restarted while it was working, so check what was done before asking again." },
  stopped: { icon: "pause", title: STOPPED },
};

function Note({ step }: { step: Extract<Step, { kind: "note" }> }) {
  if (step.tone === "warn") return <p className="turn-note is-caution">Oni read {untrusted(step.text)}, so it is being careful from here.</p>;
  if (step.tone === "error") return <Ended icon="bad" title="This didn't finish.">{step.text.replace(/`/g, "")}</Ended>;
  if (step.text === STOPPED) return <Ended icon="pause" title={STOPPED} />;
  if (/took this (turn )?over|is back/.test(step.text)) return <p className="turn-note is-switch"><ArrowLeftRight aria-hidden /><span>{step.text}</span></p>;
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
  const more = hidden.size > 0 && <li key="more" className="step-more"><button type="button" className="link" onClick={() => setAll(true)}>{hidden.size} {running ? "earlier" : "more"} {hidden.size === 1 ? "step" : "steps"}</button></li>;

  // Runs of steps become one numbered list; what Oni says between them stays between them.
  const blocks: ReactNode[] = [];
  let list: ReactNode[] = running && more ? [more] : [];
  const flush = () => { if (list.length) { blocks.push(<ol key={`l${blocks.length}`} className="steps">{list}</ol>); list = []; } };
  steps.forEach((s, i) => {
    if (s.kind === "tool") { if (!hidden.has(s.id)) list.push(<ToolLine key={s.id} step={s} n={tools.indexOf(s) + 1} stop={stopOf(s.id)} />); return; }
    if (s.kind === "thinking") return;
    if (!running && more && hidden.size) { list.push(more); }
    flush();
    blocks.push(s.kind === "text" ? <Markdown key={i} className={s.writing ? "prose is-writing" : "prose"}>{s.text}</Markdown> : <Note key={i} step={s} />);
  });
  if (!running && more && !blocks.length) list.push(more);
  flush();

  const told = steps.some((s) => s.kind === "note" && (s.tone === "error" || s.text === STOPPED));
  const ending = !running && status !== "queued" && !told ? ENDINGS[message.state ?? ""] : undefined;
  const writing = last?.kind === "text" && !!last.writing;

  return (
    <div className="turn">
      {status === "queued" && <p className="turn-note">Waiting for the message before it in this Space.</p>}
      {blocks}
      {approvals.map((a) => (
        <div key={a.id} data-testid="inline-approval" data-gate={message.id}>
          <InterruptGate tool={a.tool} input={a.input} reason={a.reason} taintOnly={a.taint_only} who={whoIs(steps, (a.input as Record<string, unknown> | null)?.recipient)}
                         onApprove={() => onAnswer(a.id, true)} onDecline={() => onAnswer(a.id, false)} />
        </div>
      ))}
      {ending && <Ended icon={ending.icon} title={ending.title}>{ending.text}</Ended>}
      {running && approvals.length === 0 && (
        <p className="turn-status" role="status">
          <i className="live-dot" aria-hidden />{live?.doing ? about(live.doing) : writing ? "Writing" : last?.kind === "tool" && last.status === "pending" ? "Working" : last?.kind === "thinking" || !last ? "Thinking" : "Working"}
          {onStop && <button type="button" className="link" onClick={onStop}>Stop</button>}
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
        {cut && <button type="button" className="link" aria-expanded={full} onClick={() => setFull((f) => !f)}>{full ? "Hide instructions" : "Instructions"}</button>}
      </div>
      <p className="ask-text" data-long={title.length > 220 || undefined}>{title}</p>
      {full && <p className="ask-full">{message.content.replace(/^⏰\s*/, "")}</p>}
    </div>
  );
}

/** A message on its way, or one that never got there. It is shown the moment you press Enter. */
export function SendingLine({ item, onRetry, onEdit, onDrop }: { item: Outgoing; onRetry: () => void; onEdit: () => void; onDrop: () => void }) {
  const why = item.error && plainError(item.error).replace(/(isn't answering\.).*/, "$1 Your message is kept here until you send it again.");
  return (
    <div className="ask" data-testid="sending-line" data-unsent={item.error ? true : undefined}>
      <div className="ask-meta"><time dateTime={new Date(item.at * 1000).toISOString()}>{clock(item.at)}</time>{!item.error && <span role="status">Sending</span>}</div>
      <p className="ask-text" data-long={item.text.length > 220 || undefined}>{item.text}</p>
      {item.error && (
        <div className="unsent" role="alert">
          <Ended icon="bad" title="Not sent.">{why}</Ended>
          <span><button type="button" className="link" onClick={onRetry}>Send again</button><button type="button" className="link" onClick={onEdit}>Edit</button><button type="button" className="link" onClick={onDrop}>Discard</button></span>
        </div>
      )}
    </div>
  );
}

export function ReplyBlock({ message, quote }: { message: StreamMessage; quote: StreamMessage | null }) {
  return (
    <div className="answer" data-testid="reply">
      {quote && <p className="answer-quote">Answering “{clip(quote.channel === "scheduled" ? taskTitle(quote.content) : quote.content, 80)}”</p>}
      <Markdown className="prose">{message.content}</Markdown>
      {message.engine === "codex" && <p className="turn-note">Answered by Codex</p>}
    </div>
  );
}
