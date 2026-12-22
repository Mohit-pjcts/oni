// Client for the Stream and Spaces API (src/oni/stream_routes.py). One conversation, filed into Spaces.
import { SseParser } from "../api";
import type { TraceEvent } from "./api";

export const BASE: string = import.meta.env?.VITE_ONI_SAME_ORIGIN ? "" : import.meta.env?.VITE_ONI_API ?? "http://127.0.0.1:8765";
export const NO_SPACE = "none";

export interface SpaceInfo {
  id: string; aliases: string[]; description: string; files: string; output_dir: string; status: "active" | "archived";
  note: string; working_log: string; running: boolean; queued: number; tainted: string[]; session: string | null;
  context_tokens: number; last_at: number | null; examples: number; recent: boolean;
}
export interface SpaceState { running: boolean; queued: number; tainted: string[]; session: string | null; context_tokens: number; last_at: number | null }
export interface StreamMessage {
  id: number; thread_id: string; role: "user" | "assistant"; content: string; engine: string | null; created_at: number;
  channel: string | null; turn_id: string | null; reply_to: number | null; space: string;
  /** How a message of yours ended, kept by Oni: the only thing that still says so after a reload. */
  state?: "queued" | "running" | "done" | "failed" | "stopped" | "interrupted" | null;
}
export interface StreamApproval {
  id: string; tool: string; input: unknown; reason: string; space: string | null; taint_only: boolean; message_id: number | null;
  job?: string | null;  // set for a background job's approval (no Space)
}
export interface StreamPage {
  messages: StreamMessage[];
  queued: Record<string, { message_id: number; text: string; running: boolean }[]>;
  running: Record<string, { message_id: number; turn_id: string | null }>;
  approvals: StreamApproval[];
}
export interface SendResult { message_id: number; space: string; route: string; score: number; position: number; suggest: { name: string; description: string } | null }
export interface StreamEvent { type: string; space: string | null; message_id: number | null; data: Record<string, any>; ts: number }
export interface ConversationTurn { index: number; user: { content: string } | null; events: TraceEvent[]; reply: string | null }
export interface Example { id: number; text: string; source: string; created_at: number }

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(BASE + path, {
    method, headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let detail = "";
    try { detail = (await r.json()).detail ?? ""; } catch { /* no body */ }
    throw new Error(detail || `${method} ${path} -> ${r.status}`);
  }
  return r.status === 204 ? (undefined as T) : r.json();
}

const q = (params: Record<string, string | number | null | undefined>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") s.set(k, String(v));
  const str = s.toString();
  return str ? `?${str}` : "";
};

export const streamApi = {
  spaces: () => call<{ spaces: SpaceInfo[]; none: SpaceState }>("GET", "/spaces"),
  createSpace: (name: string, description: string) => call<SpaceInfo>("POST", "/spaces", { name, description }),
  declineSpace: (name: string) => call<void>("POST", "/spaces/decline", { name }),
  setStatus: (id: string, status: "active" | "archived") => call<SpaceInfo>("PATCH", `/spaces/${encodeURIComponent(id)}`, { status }),
  stop: (id: string) => call<{ stopped: boolean }>("POST", `/spaces/${encodeURIComponent(id)}/stop`),
  untaint: (id: string) => call<{ released: number }>("POST", `/spaces/${encodeURIComponent(id)}/untaint`),
  examples: (id: string) => call<Example[]>("GET", `/spaces/${encodeURIComponent(id)}/examples`),
  forget: (exampleId: number) => call<void>("DELETE", `/router/examples/${exampleId}`),
  trust: (kind: "site" | "sender", value: string) => call<void>("POST", "/trusted", { kind, value }),
  send: (text: string, space?: string | null, attachments: string[] = [], channel = "dashboard") =>
    call<SendResult>("POST", "/stream", { text, space: space || null, channel, attachments }),
  page: (opts: { after?: number; before?: number | null; limit?: number; space?: string | null; q?: string | null; since?: number | null } = {}) =>
    call<StreamPage>("GET", `/stream${q({ after: opts.after, before: opts.before, limit: opts.limit ?? 40, space: opts.space, q: opts.q, since: opts.since })}`),
  turn: (turnId: string) => call<ConversationTurn>("GET", `/stream/turn/${encodeURIComponent(turnId)}`),
  /** You are about to write: let Oni get a session ready, in the Space the draft points to or else in this one. Costs no model call. */
  warm: (space: string, draft = "") => call<{ warm: boolean }>("POST", `/stream/warm${q({ space })}`, { text: draft }),
  correct: (messageId: number, space: string) => call<{ message_id: number; space: string; queued: boolean; files: string[] }>("PATCH", `/stream/${messageId}`, { space }),
  cancel: (messageId: number) => call<void>("DELETE", `/stream/${messageId}`),
  answer: (approvalId: string, approved: boolean) => call<unknown>("POST", `/approvals/${approvalId}`, { approved }),
};

/** Follow /stream/events until aborted. Each yielded value is one Stream event. */
export async function* streamEvents(signal: AbortSignal): AsyncGenerator<StreamEvent> {
  const r = await fetch(BASE + "/stream/events", { signal });
  if (!r.ok || !r.body) throw new Error(`/stream/events -> ${r.status}`);
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    for (const ev of parser.push(decoder.decode(value, { stream: true }))) {
      if (ev.data && typeof ev.data.type === "string") yield ev.data as unknown as StreamEvent;
    }
  }
}

/** The site of a taint reason ("fetch_web read https://x.com/a, which…" -> "x.com"), for "Always trust". */
export function taintSite(reason: string): string | null {
  const m = reason.match(/https?:\/\/([^/\s,]+)/);
  return m ? m[1].toLowerCase() : null;
}

/** Short label for a tool name: mcp__oni__search_vault -> search_vault. */
export const shortTool = (name: string) => name.replace(/^mcp__[^_]+__/, "");

/** One-line peek at a tool's input, like Claude Code's `Read(path)`. */
export function peek(input: unknown, max = 80): string {
  if (input === null || input === undefined) return "";
  if (typeof input !== "object") return String(input).slice(0, max);
  const obj = input as Record<string, unknown>;
  const first = ["query", "command", "file_path", "path", "url", "goal", "question", "note", "title", "prompt", "text", "message", "recipient"]
    .map((k) => obj[k]).find((v) => typeof v === "string" && v);
  const text = typeof first === "string" ? first : JSON.stringify(obj);
  return text.length > max ? text.slice(0, max - 1) + "…" : text;
}

/** What "Always trust" would add for a taint reason: the site of a web read, or the sender of messages. */
export function trustFor(reason: string): { kind: "site" | "sender"; value: string } | null {
  const site = taintSite(reason);
  if (site) return { kind: "site", value: site };
  const m = reason.match(/read messages from (.+)$/);
  return m && m[1] !== "an unknown sender" ? { kind: "sender", value: m[1].trim() } : null;
}
