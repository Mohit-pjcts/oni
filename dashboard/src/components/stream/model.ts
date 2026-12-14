// Panel C's state: the visible slice of the Stream plus what is happening live. A pure reducer, so it is unit-tested.
import type { StreamApproval, StreamEvent, StreamMessage, StreamPage } from "@/lib/stream";

export type StepStatus = "pending" | "ok" | "error";
export type LiveStep =
  | { kind: "tool"; id: string; name: string; input: unknown; agent: string | null; status: StepStatus; preview: string | null }
  | { kind: "text"; text: string; agent: string | null }
  | { kind: "thinking"; text: string; agent: string | null }
  | { kind: "note"; tone: "warn" | "error" | "info"; text: string };

export interface LiveTurn { status: "queued" | "running" | "done" | "error"; turnId: string | null; steps: LiveStep[]; startedAt: number | null; endedAt: number | null }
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
}

export const initialState = (filter: Filter = { space: null, q: null, since: null }): StreamState => ({
  filter, messages: [], live: {}, approvals: [], suggestions: [], reopens: [], jobs: [], system: [], hasMore: true,
});

export type Action =
  | { type: "page"; page: StreamPage; older: boolean; limit: number }
  | { type: "event"; event: StreamEvent }
  | { type: "filter"; filter: Filter }
  | { type: "dismissSuggestion"; messageId: number }
  | { type: "dismissReopen"; messageId: number }
  | { type: "dismissJob"; id: string };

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
  switch (kind) {
    case "tool_use":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "tool", id: d.id, name: d.name, input: d.input, agent: d.agent ?? null, status: "pending", preview: null }] }));
    case "tool_result":
      return withTurn(state, id, (t) => ({ ...t, steps: t.steps.map((s) => (s.kind === "tool" && s.id === d.id ? { ...s, status: d.ok === false ? "error" : "ok", preview: d.preview ?? null } : s)) }));
    case "text":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "text", text: d.text ?? "", agent: d.agent ?? null }] }));
    case "thinking": {
      return withTurn(state, id, (t) => {
        const last = t.steps[t.steps.length - 1];
        if (last?.kind === "thinking" && last.agent === (d.agent ?? null)) {
          return { ...t, steps: [...t.steps.slice(0, -1), { ...last, text: last.text + "\n" + (d.text ?? "") }] };
        }
        return { ...t, steps: [...t.steps, { kind: "thinking", text: d.text ?? "", agent: d.agent ?? null }] };
      });
    }
    case "taint":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "note", tone: "warn", text: `tainted: ${d.reason ?? d.tool}` }] }));
    case "engine_switch":
      return withTurn(state, id, (t) => ({ ...t, steps: [...t.steps, { kind: "note", tone: "info", text: `switched to ${d.to}: ${d.reason ?? ""}` }] }));
    case "error":
      return withTurn(state, id, (t) => ({ ...t, status: "error", steps: [...t.steps, { kind: "note", tone: "error", text: d.message ?? "error" }] }));
    case "result":
      return withTurn(state, id, (t) => ({ ...t, status: d.is_error ? "error" : "done", endedAt: e.ts }));
    default:
      return state;
  }
}

export function reduce(state: StreamState, action: Action): StreamState {
  switch (action.type) {
    case "filter":
      return initialState(action.filter);
    case "page": {
      const merged = action.older ? [...action.page.messages, ...state.messages] : action.page.messages;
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
      return { ...state, messages: unique, live, jobs: action.older ? state.jobs : [], approvals: action.older ? state.approvals : action.page.approvals,
               hasMore: action.page.messages.length >= action.limit };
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
          const s = withTurn(state, e.message_id, (t) => ({ ...t, status: "queued" }));
          if (!matches(f, e.space)) return s;
          const m: StreamMessage = { id: e.message_id, thread_id: "", role: "user", content: e.data.content, engine: null, created_at: e.ts,
                                     channel: e.data.channel ?? null, turn_id: null, reply_to: null, space: e.space ?? "none" };
          return { ...s, messages: upsertMessage(s.messages, m) };
        }
        case "running":
          return e.message_id === null ? state : withTurn(state, e.message_id, (t) => ({ ...t, status: "running", turnId: e.data.turn_id ?? t.turnId, startedAt: e.ts }));
        case "reply": {
          if (e.message_id === null) return state;
          let s = withTurn(state, e.message_id, (t) => ({ ...t, status: t.status === "error" ? "error" : "done", endedAt: t.endedAt ?? e.ts }));
          if (matches(f, e.space) && e.data.reply_id) {
            const m: StreamMessage = { id: e.data.reply_id, thread_id: "", role: "assistant", content: e.data.content ?? "", engine: null,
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
          return { ...state, system: [...state.system, { id: `r${e.ts}`, space: e.space, ts: e.ts, text: "context rolled over: a fresh session starts from the Working Log" }] };
        case "working_log":
          return { ...state, system: [...state.system, { id: `w${e.ts}`, space: e.space, ts: e.ts, text: `Working Log updated (${e.data.note ?? ""})` }] };
        case "untainted":
          return { ...state, system: [...state.system, { id: `u${e.ts}`, space: e.space, ts: e.ts, text: `untainted${e.data.released ? `, released ${e.data.released} waiting action(s)` : ""}` }] };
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
