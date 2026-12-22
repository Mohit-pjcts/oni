// The conversation's state: the visible slice of the Stream plus what is happening live. A pure reducer, so it is unit-tested.
import type { StreamApproval, StreamEvent, StreamMessage, StreamPage } from "@/lib/stream";

export type StepStatus = "pending" | "ok" | "error";
export type LiveStep =
  | { kind: "tool"; id: string; name: string; input: unknown; agent: string | null; status: StepStatus; preview: string | null }
  /** `writing`: still arriving word by word; the whole text replaces it. */
  | { kind: "text"; text: string; agent: string | null; writing?: boolean }
  | { kind: "thinking"; text: string; agent: string | null }
  | { kind: "note"; tone: "warn" | "error" | "info"; text: string };

export interface LiveTurn { status: "queued" | "running" | "done" | "error"; turnId: string | null; steps: LiveStep[]; startedAt: number | null; endedAt: number | null;
  /** The next words begin a block. False after joining a turn half way: the rest of a sentence without its start is worse than
   *  nothing, so words are held until the block they belong to is whole. */
  fresh?: boolean;
  /** What Oni has just started on, before there is a step to show for it. Live only, like the words. */
  doing?: { what: "thinking" | "tool"; tool: string | null } | null }
/** Something you sent that Oni has not confirmed yet, or that never arrived. */
export interface Outgoing { key: string; text: string; space: string | null; files: string[]; at: number; error: string | null }
export interface Suggestion { messageId: number; name: string; description: string }
/** A message named an archived Space: offer to reopen it and move the message there. */
export interface Reopen { messageId: number; space: string }
export interface JobApproval { id: string; job: string; tool: string; reason: string; input: unknown }
export interface SystemLine { id: string; space: string | null; ts: number; text: string }

export interface Filter { space: string | null; q: string | null; since: number | null }

export interface StreamState {
  filter: Filter;
  messages: StreamMessage[];
  live: Record<number, LiveTurn>;
  approvals: StreamApproval[];
  suggestions: Suggestion[];
  reopens: Reopen[];
  jobs: JobApproval[];
  system: SystemLine[];
  hasMore: boolean;
  outbox: Outgoing[];
}

export const initialState = (filter: Filter = { space: null, q: null, since: null }): StreamState => ({
  filter, messages: [], live: {}, approvals: [], suggestions: [], reopens: [], jobs: [], system: [], hasMore: true, outbox: [],
});

export type Action =
  | { type: "page"; page: StreamPage; older: boolean; limit: number }
  | { type: "event"; event: StreamEvent }
  | { type: "filter"; filter: Filter; messages?: StreamMessage[] }
  | { type: "sending"; item: Outgoing }
  | { type: "sent"; key: string; messageId: number; space: string; now: number }
  | { type: "unsent"; key: string; error: string }
  | { type: "dropped"; key: string }
  | { type: "catchUp"; messageId: number; steps: LiveStep[] }
  | { type: "dismissSuggestion"; messageId: number }
  | { type: "dismissReopen"; messageId: number }
  | { type: "dismissJob"; id: string };

/** What a filter would show of messages already here, so switching Space never blanks the page while the real answer loads. */
export const preview = (messages: StreamMessage[], f: Filter): StreamMessage[] =>
  f.q || f.since !== null ? [] : f.space === null ? messages : messages.filter((m) => m.space === f.space);

const matches = (f: Filter, space: string | null | undefined) => (f.space === null || f.space === space) && !f.q && f.since === null;

function upsertMessage(list: StreamMessage[], m: StreamMessage): StreamMessage[] {
  if (list.some((x) => x.id === m.id)) return list.map((x) => (x.id === m.id ? { ...x, ...m } : x));
  return [...list, m].sort((a, b) => a.id - b.id);
}

function withTurn(state: StreamState, id: number, fn: (t: LiveTurn) => LiveTurn): StreamState {
  const t = state.live[id] ?? { status: "running", turnId: null, steps: [], startedAt: null, endedAt: null };
  return { ...state, live: { ...state.live, [id]: fn(t) } };
}

function onTurnEvent(state: StreamState, e: StreamEvent): StreamState {
  const id = e.message_id;
  const kind = e.type.slice("turn.".length);
  const d = e.data;
  if (kind === "approval_request") {
    const a: StreamApproval = { id: d.id, tool: d.tool, input: d.input, reason: d.reason, space: e.space ?? "none", taint_only: !!d.taint_only, message_id: id };
    return { ...state, approvals: [...state.approvals.filter((x) => x.id !== a.id), a] };
  }
  if (kind === "approval_resolved") return { ...state, approvals: state.approvals.filter((x) => x.id !== d.id) };
  if (id === null) return state;
  if (kind === "doing") return withTurn(state, id, (t) => ({ ...t, doing: { what: d.what === "tool" ? "tool" : "thinking", tool: d.tool ?? null } }));
  if (state.live[id]?.doing) state = withTurn(state, id, (t) => ({ ...t, doing: null }));
  switch (kind) {
    case "delta": {
      if (d.agent) return state;  // a helper's words are its own business until it reports back
      return withTurn(state, id, (t) => {
        const last = t.steps[t.steps.length - 1];
        if (last?.kind === "text" && last.writing) return { ...t, steps: [...t.steps.slice(0, -1), { ...last, text: last.text + (d.text ?? "") }] };
        return t.fresh ? { ...t, fresh: false, steps: [...t.steps, { kind: "text", text: d.text ?? "", agent: null, writing: true }] } : t;
      });
    }
    case "tool_use":
      return withTurn(state, id, (t) => t.steps.some((s) => s.kind === "tool" && s.id === d.id) ? t : ({ ...t, fresh: true, steps: [...settled(t.steps), { kind: "tool", id: d.id, name: d.name, input: d.input, agent: d.agent ?? null, status: "pending", preview: null }] }));
    case "tool_result":
      return withTurn(state, id, (t) => ({ ...t, fresh: true, steps: t.steps.map((s) => (s.kind === "tool" && s.id === d.id ? { ...s, status: d.ok === false ? "error" : "ok", preview: d.preview ?? null } : s)) }));
    case "text":
      return withTurn(state, id, (t) => {
        const whole: LiveStep = { kind: "text", text: d.text ?? "", agent: d.agent ?? null }, at = d.agent ? -1 : t.steps.findIndex((s) => s.kind === "text" && s.writing);
        return { ...t, fresh: true, steps: at < 0 ? [...t.steps, whole] : t.steps.map((s, i) => (i === at ? whole : s)) };
      });
    case "thinking": {
      return withTurn(state, id, (t) => {
        const last = t.steps[t.steps.length - 1];
        if (last?.kind === "thinking" && last.agent === (d.agent ?? null)) {
          return { ...t, fresh: true, steps: [...t.steps.slice(0, -1), { ...last, text: last.text + "\n" + (d.text ?? "") }] };
        }
        return { ...t, fresh: true, steps: [...t.steps, { kind: "thinking", text: d.text ?? "", agent: d.agent ?? null }] };
      });
    }
    case "taint":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "note", tone: "warn", text: `tainted: ${d.reason ?? d.tool}` }] }));
    case "engine_switch":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "note", tone: "info", text: switched(String(d.to ?? ""), String(d.reason ?? "")) }], fresh: true }));
    case "error":
      return withTurn(state, id, (t) => ({ ...t, status: "error", steps: [...settled(t.steps), d.kind === "cancelled" ? { kind: "note", tone: "info", text: STOPPED } : { kind: "note", tone: "error", text: d.message ?? "error" }] }));
    case "result":
      return withTurn(state, id, (t) => ({ ...t, status: d.is_error ? "error" : "done", endedAt: e.ts }));
    default:
      return state;
  }
}

export const STOPPED = "You stopped this.";
const settled = (steps: LiveStep[]) => steps.map((s) => (s.kind === "text" && s.writing ? { ...s, writing: false } : s));

/** Another engine took the turn over, in words. */
export function switched(to: string, reason: string): string {
  const who = to ? to.charAt(0).toUpperCase() + to.slice(1) : "The other engine";
  const why = /log.?in|auth|sign/i.test(reason) ? "Claude's login has expired" : /limit|usage|quota/i.test(reason) ? "Claude's usage limit is reached for now" : "Claude can't run right now";
  return to === "claude" ? "Claude is back and took this over." : `${who} took this over, because ${why}.`;
}

export function reduce(state: StreamState, action: Action): StreamState {
  switch (action.type) {
    case "filter":
      // Turns in flight, open questions and unsent messages belong to the conversation, not to the view of it.
      return { ...initialState(action.filter), messages: action.messages ?? [], live: state.live, approvals: state.approvals, jobs: state.jobs, outbox: state.outbox };
    case "sending":
      return { ...state, outbox: [...state.outbox.filter((o) => o.key !== action.item.key), action.item] };
    case "unsent":
      return { ...state, outbox: state.outbox.map((o) => (o.key === action.key ? { ...o, error: action.error } : o)) };
    case "dropped":
      return { ...state, outbox: state.outbox.filter((o) => o.key !== action.key) };
    case "sent": {
      const item = state.outbox.find((o) => o.key === action.key), outbox = state.outbox.filter((o) => o.key !== action.key);
      // The live event usually gets here first; if not, the message takes its real place now.
      if (!item || !matches(state.filter, action.space) || state.messages.some((m) => m.id === action.messageId)) return { ...state, outbox };
      const m: StreamMessage = { id: action.messageId, thread_id: "", role: "user", content: item.text, engine: null, created_at: action.now, channel: "dashboard", turn_id: null, reply_to: null, space: action.space };
      return { ...state, outbox, messages: upsertMessage(state.messages, m) };
    }
    case "catchUp":
      return withTurn(state, action.messageId, (t) => {
        // The record of the turn so far, then whatever arrived here since and is not in it yet.
        const ids = new Set(action.steps.flatMap((s) => (s.kind === "tool" ? [s.id] : []))), texts = new Set(action.steps.flatMap((s) => (s.kind === "tool" ? [] : [s.text])));
        const careful = action.steps.some((s) => s.kind === "note" && s.tone === "warn");
        const live = new Map(t.steps.flatMap((s) => (s.kind === "tool" ? [[s.id, s] as const] : [])));
        const steps = action.steps.map((s) => (s.kind === "tool" && s.status === "pending" ? live.get(s.id) ?? s : s));
        return { ...t, steps: [...steps, ...t.steps.filter((s) => (s.kind === "tool" ? !ids.has(s.id) : !texts.has(s.text) && !(s.kind === "note" && s.tone === "warn" && careful)))] };
      });
    case "page": {
      // A fresh first page replaces what it covers. What you had scrolled back to stays, as long as the two still join up.
      const from = action.page.messages[0]?.id, joined = !action.older && from !== undefined && state.filter.since === null && state.messages.some((m) => m.id >= from);
      const earlier = joined ? state.messages.filter((m) => m.id < from) : [];
      const merged = action.older ? [...action.page.messages, ...state.messages] : [...earlier, ...action.page.messages];
      const unique = [...new Map(merged.map((m) => [m.id, m])).values()].sort((a, b) => a.id - b.id);
      const live = { ...state.live };
      if (!action.older) {
        const active = new Set(Object.values(action.page.queued).flat().map((item) => item.message_id));
        for (const [id, turn] of Object.entries(live)) {
          if (!active.has(Number(id)) && (turn.status === "running" || turn.status === "queued")) {
            live[Number(id)] = { ...turn, status: "done" };
          }
        }
      }
      for (const [, q] of Object.entries(action.page.queued)) {
        for (const item of q) if (!live[item.message_id]) live[item.message_id] = { status: item.running ? "running" : "queued", turnId: null, steps: [], startedAt: null, endedAt: null };
      }
      for (const [, r] of Object.entries(action.page.running)) {
        live[r.message_id] = { ...(live[r.message_id] ?? { steps: [], startedAt: null, endedAt: null }), status: "running", turnId: r.turn_id };
      }
      // The page may have closed after Oni had a message but before it said so: that message is here, so it must not be offered again.
      const arrived = (o: Outgoing) => unique.some((m) => m.role === "user" && m.content === o.text && m.created_at >= o.at - 2);
      return { ...state, outbox: state.outbox.filter((o) => !arrived(o)), messages: unique, live, jobs: action.older ? state.jobs : [], approvals: action.older ? state.approvals : action.page.approvals,
               hasMore: earlier.length ? state.hasMore : action.page.messages.length >= action.limit };
    }
    case "dismissReopen":
      return { ...state, reopens: state.reopens.filter((r) => r.messageId !== action.messageId) };
    case "dismissSuggestion":
      return { ...state, suggestions: state.suggestions.filter((s) => s.messageId !== action.messageId) };
    case "dismissJob":
      return { ...state, jobs: state.jobs.filter((j) => j.id !== action.id) };
    case "event": {
      const e = action.event;
      const f = state.filter;
      if (e.type.startsWith("turn.")) return onTurnEvent(state, e);
      switch (e.type) {
        case "message": {
          if (e.message_id === null) return state;
          const mine = state.outbox.find((o) => !o.error && o.text === e.data.content);
          const s = { ...withTurn(state, e.message_id, (t) => ({ ...t, status: t.status === "running" && t.turnId ? t.status : "queued" })), outbox: mine ? state.outbox.filter((o) => o !== mine) : state.outbox };
          if (!matches(f, e.space)) return s;
          const m: StreamMessage = { id: e.message_id, thread_id: "", role: "user", content: e.data.content, engine: null, created_at: e.ts,
                                     channel: e.data.channel ?? null, turn_id: null, reply_to: null, space: e.space ?? "none" };
          return { ...s, messages: upsertMessage(s.messages, m) };
        }
        case "running":
          return e.message_id === null ? state : withTurn(state, e.message_id, (t) => ({ ...t, status: "running", turnId: e.data.turn_id ?? t.turnId, startedAt: e.ts, fresh: true }));
        case "reply": {
          if (e.message_id === null) return state;
          let s = withTurn(state, e.message_id, (t) => ({ ...t, status: t.status === "error" ? "error" : "done", endedAt: t.endedAt ?? e.ts }));
          if (matches(f, e.space) && e.data.reply_id) {
            const m: StreamMessage = { id: e.data.reply_id, thread_id: "", role: "assistant", content: e.data.content ?? "", engine: e.data.engine ?? null,
                                       created_at: e.ts, channel: null, turn_id: s.live[e.message_id]?.turnId ?? null, reply_to: e.message_id, space: e.space ?? "none" };
            s = { ...s, messages: upsertMessage(s.messages, m) };
          }
          return s;
        }
        case "refiled": {
          const id = e.message_id;
          const moved = state.messages.map((m) => (m.id === id || m.reply_to === id ? { ...m, space: e.space ?? m.space } : m));
          const kept = f.space === null ? moved : moved.filter((m) => m.space === f.space);
          return { ...state, messages: kept };
        }
        case "cancelled":
          return { ...state, messages: state.messages.filter((m) => m.id !== e.message_id) };
        case "suggest_reopen":
          if (e.message_id === null || state.reopens.some((r) => r.space === e.data.space)) return state;
          return { ...state, reopens: [...state.reopens, { messageId: e.message_id, space: String(e.data.space) }] };
        case "suggest_space":
          if (e.message_id === null || state.suggestions.some((s) => s.name.toLowerCase() === String(e.data.name).toLowerCase())) return state;
          return { ...state, suggestions: [...state.suggestions, { messageId: e.message_id, name: e.data.name, description: e.data.description ?? "" }] };
        case "job_resolved":
          return { ...state, jobs: state.jobs.filter((j) => j.id !== e.data.id), approvals: state.approvals.filter((a) => a.id !== e.data.id) };
        case "job_approval":
          return { ...state, jobs: [...state.jobs.filter((j) => j.id !== e.data.id), { id: e.data.id, job: e.data.job, tool: e.data.tool, reason: e.data.reason ?? "", input: e.data.input }] };
        case "rollover":
          return { ...state, system: [...state.system, { id: `r${e.ts}`, space: e.space, ts: e.ts, text: "A fresh start for Oni here: it carries on from the Working Log." }] };
        case "working_log":
          return { ...state, system: [...state.system, { id: `w${e.ts}`, space: e.space, ts: e.ts, text: "Working Log brought up to date." }] };
        case "untainted":
          return { ...state, system: [...state.system, { id: `u${e.ts}`, space: e.space, ts: e.ts, text: `Back to normal${e.data.released ? `: ${e.data.released} waiting ${e.data.released === 1 ? "action went" : "actions went"} ahead` : ""}.` }] };
        default:
          return state;
      }
    }
  }
}

/** The user message a reply answers, when other messages came in between (overlapping turns quote their message). */
export function needsQuote(messages: StreamMessage[], index: number): StreamMessage | null {
  const m = messages[index];
  if (m.role !== "assistant" || m.reply_to === null) return null;
  const prev = messages[index - 1];
  if (prev && prev.id === m.reply_to) return null;
  return messages.find((x) => x.id === m.reply_to) ?? null;
}
