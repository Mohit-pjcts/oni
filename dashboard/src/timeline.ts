// Pure reducer: turns the backend's event stream into the items the chat renders.
import type { OniEvent, StoredMessage } from "./api";

export type Item =
  | { kind: "user"; id: string; text: string }
  | { kind: "assistant"; id: string; text: string }
  | { kind: "thinking"; id: string; text: string }
  | { kind: "tool"; id: string; name: string; input: unknown; agent: string | null; status: "running" | "ok" | "error"; preview?: string }
  | { kind: "approval"; id: string; tool: string; input: unknown; reason: string; status: "pending" | "approved" | "declined" }
  | { kind: "taint"; id: string; reason: string }
  | { kind: "switch"; id: string; from: string; to: string; reason: string }
  | { kind: "error"; id: string; message: string };

export interface View {
  items: Item[];
  running: boolean;
  tainted: boolean;
  usage?: { five_hour: number | null; seven_day: number | null; status: string | null };
  costUsd?: number;
  sawText: boolean; // assistant text already shown this turn (result.text would duplicate it)
}

export const emptyView = (): View => ({ items: [], running: false, tainted: false, sawText: false });

// The voice route appends a spoken-answer instruction to what Oni is asked; it is for the model, not for reading.
const VOICE_HINT = /\n\n\(This will be read aloud:[\s\S]*\)\s*$/;
export const stripVoiceHint = (text: string) => text.replace(VOICE_HINT, "");

export function fromHistory(messages: StoredMessage[]): View {
  const v = emptyView();
  v.items = messages.map((m) => ({ kind: m.role, id: `m${m.id}`, text: m.role === "user" ? stripVoiceHint(m.content) : m.content }) as Item);
  return v;
}

export function addUser(v: View, text: string): View {
  return { ...v, items: [...v.items, { kind: "user", id: `u${v.items.length}-${Date.now()}`, text }] };
}

const short = (s: unknown, n = 400) => (typeof s === "string" ? s : JSON.stringify(s) ?? "").slice(0, n);

export function applyEvent(v: View, e: OniEvent): View {
  const d = e.data;
  const id = `e${v.items.length}-${e.ts}`;
  switch (e.type) {
    case "turn_started":
      return { ...v, running: true, tainted: false, sawText: false, costUsd: undefined };
    case "text":
      if (d.agent) return v; // a subagent's chatter is not the answer
      return { ...v, sawText: true, items: [...v.items, { kind: "assistant", id, text: d.text }] };
    case "thinking":
      if (d.agent || !d.text) return v;
      return { ...v, items: [...v.items, { kind: "thinking", id, text: d.text }] };
    case "tool_use":
      return { ...v, items: [...v.items, { kind: "tool", id: d.id, name: d.name, input: d.input, agent: d.agent ?? null, status: "running" }] };
    case "tool_result":
      return { ...v, items: v.items.map((i) => (i.kind === "tool" && i.id === d.id ? { ...i, status: d.ok ? "ok" : "error", preview: short(d.preview) } : i)) };
    case "approval_request":
      return { ...v, items: [...v.items, { kind: "approval", id: d.id, tool: d.tool, input: d.input, reason: d.reason, status: "pending" }] };
    case "approval_resolved":
      return { ...v, items: v.items.map((i) => (i.kind === "approval" && i.id === d.id ? { ...i, status: d.approved ? "approved" : "declined" } : i)) };
    case "taint":
      return { ...v, tainted: true, items: [...v.items, { kind: "taint", id, reason: d.reason }] };
    case "usage":
      return { ...v, usage: { five_hour: d.five_hour ?? null, seven_day: d.seven_day ?? null, status: d.status ?? null } };
    case "result": {
      const items = !v.sawText && d.text && !d.is_error ? [...v.items, { kind: "assistant" as const, id, text: d.text }] : v.items;
      return { ...v, running: false, items, costUsd: d.cost_usd };
    }
    case "engine_switch":
      return { ...v, items: [...v.items, { kind: "switch", id, from: d.from, to: d.to, reason: d.reason }] };
    case "error":
      return { ...v, running: false, items: [...v.items, { kind: "error", id, message: d.message ?? "Something went wrong." }] };
    default:
      return v;
  }
}

/** Pending approvals can be answered from any item list; used to show a count badge. */
export const pendingApprovals = (v: View) => v.items.filter((i) => i.kind === "approval" && i.status === "pending");
