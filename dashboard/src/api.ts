// Typed client for the Oni backend (docs: src/oni/server.py). No framework imports so it is unit-testable.

export type EventType =
  | "turn_started" | "text" | "thinking" | "tool_use" | "tool_result" | "approval_request"
  | "approval_resolved" | "taint" | "usage" | "result" | "error" | "engine_switch" | "phone_action" | "vault_touch";

export interface OniEvent {
  type: EventType;
  data: Record<string, any>;
  ts: number;
}

export interface Thread { id: string; title: string; project_id: string | null; engine: string; updated_at: number; running?: boolean }
export interface StoredMessage { id: number; role: "user" | "assistant"; content: string; created_at: number }
export interface Health {
  status: string;
  engine: string;
  active_turns: string[];
  usage: { five_hour: number | null; seven_day: number | null; status: string | null; resets_at: number | null };
  defer_background: boolean;
}
export interface Task { id: string; ref: string; column: string; priority: string; title: string; description: string; position: number; updated_at: string }
export const COLUMNS = ["todo", "in-progress", "in-review", "done"] as const;
export interface PendingFact { id: number; content: string; thread_id: string | null; status: string; created_at: number }
export interface ReviewReport { deferred: boolean; threads_scanned: number; proposed: string[]; errors: string[] }
export interface PreApproval { tool: string; recipients: string[] }
export interface AutomationRun { started_at: number; status: string; summary: string; thread_id: string | null }
export interface Automation { id: string; name: string; goal: string; hour: number | null; pre_approved: PreApproval[]; enabled: boolean; last_run: AutomationRun | null }
export interface BriefSettings { enabled: boolean; hour: number; quiet_start: number; quiet_end: number }
export interface AlertSettings { enabled: boolean; quiet_start: number; quiet_end: number; lead_minutes: number }
export interface AlertEntry { id: number; created_at: number; text: string; delivered: number; note: string }
export interface BriefEntry { id: number; created_at: number; text: string; delivered: number; note: string }
export interface TurnSummary {
  turn_id: string; thread_id: string; thread_title: string; started_at: number; duration_s: number; prompt: string;
  tools: number; tool_errors: number; tainted: boolean; approvals: number; status: "ok" | "error" | "running";
  error: string | null; cost_usd: number | null;
}
export interface TraceStep {
  type: string; ts: number; data: Record<string, any>;
  result?: { ok?: boolean; preview?: string; took_s: number } | null;
}
export interface TurnTrace { summary: TurnSummary; steps: TraceStep[] }
export interface PendingApproval { id: string; thread_id: string; tool: string; input: unknown; reason: string }
export interface VaultGraphData {
  version: string;
  root: string;
  nodes: { id: string; title: string; folder: string; degree: number }[];
  links: [number, number][];
}
export interface AgentNodeData { id: string; kind: "supervisor" | "subagent" | "toolbox" | "tool"; label: string; group: string; doc?: string; tool_name?: string }
export interface AgentGraphData { nodes: AgentNodeData[]; links: [string, string][] }
export interface MediaItem { path: string; kind: string; prompt?: string; engine?: string; cost_usd?: number; created_at: number }

/** Parse a stream of SSE text chunks into events. Handles chunks split anywhere, CRLF, and comment pings. */
export class SseParser {
  private buffer = "";

  push(chunk: string): OniEvent[] {
    this.buffer += chunk.replace(/\r\n/g, "\n");
    const out: OniEvent[] = [];
    let at: number;
    while ((at = this.buffer.indexOf("\n\n")) !== -1) {
      const block = this.buffer.slice(0, at);
      this.buffer = this.buffer.slice(at + 2);
      let name: string | null = null;
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) name = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trim());
      }
      if (name && data.length) {
        try {
          const payload = JSON.parse(data.join("\n"));
          out.push({ type: name as EventType, data: payload.data ?? {}, ts: payload.ts ?? 0 });
        } catch {
          // a malformed block is dropped rather than killing the stream
        }
      }
    }
    return out;
  }
}

export class OniApi {
  constructor(
    // VITE_ONI_SAME_ORIGIN=1 is set for the build the backend itself serves (phone/PWA): relative URLs.
    private base: string = import.meta.env?.VITE_ONI_SAME_ORIGIN ? "" : import.meta.env?.VITE_ONI_API ?? "http://127.0.0.1:8765",
  ) {}

  private async json<T>(path: string, init?: RequestInit): Promise<T> {
    const r = await fetch(this.base + path, init);
    if (!r.ok) throw new Error(`${init?.method ?? "GET"} ${path} -> ${r.status}`);
    return r.status === 204 ? (undefined as T) : r.json();
  }

  health = () => this.json<Health>("/health");
  threads = () => this.json<Thread[]>("/threads");
  newThread = (title = "New thread") =>
    this.json<Thread>("/threads", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title }) });
  renameThread = (id: string, title: string) =>
    this.json<Thread>(`/threads/${id}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ title }) });
  deleteThread = (id: string) => this.json<void>(`/threads/${id}`, { method: "DELETE" });
  messages = (id: string) => this.json<StoredMessage[]>(`/threads/${id}/messages`);
  stop = (id: string) => this.json<{ stopped: boolean }>(`/threads/${id}/stop`, { method: "POST" });
  answer = (approvalId: string, approved: boolean) =>
    this.json<{ resolved: boolean }>(`/approvals/${approvalId}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ approved }) });
  historyTurns = (threadId?: string) => this.json<TurnSummary[]>(`/history/turns${threadId ? `?thread_id=${threadId}` : ""}`);
  historyTrace = (turnId: string) => this.json<TurnTrace>(`/history/trace/${turnId}`);
  alerts = () => this.json<{ settings: AlertSettings; history: AlertEntry[] }>("/alerts");
  patchAlerts = (patch: Partial<AlertSettings>) =>
    this.json<AlertSettings>("/alerts", { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) });
  checkAlerts = () => this.json<{ status: string; items?: number; lines?: number; error?: string }>("/alerts/check-now", { method: "POST" });
  clearAlerts = () => this.json<void>("/alerts/history", { method: "DELETE" });
  voiceSession = () => this.json<{ signed_url: string; credits_left: number; thread_id: string }>("/voice/session");
  voiceCredits = () => this.json<{ credits_left: number; floor: number; low: boolean }>("/voice/credits");
  voiceAsk = (request: string) =>
    this.json<{ text: string }>("/voice/ask", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ request }) });
  board = () => this.json<Task[]>("/board");
  addTask = (title: string, column = "todo", priority = "medium") =>
    this.json<Task>("/board", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title, column, priority }) });
  patchTask = (ref: string, patch: Partial<Pick<Task, "title" | "description" | "priority" | "column">>) =>
    this.json<Task>(`/board/${ref}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) });
  deleteTask = (ref: string) => this.json<Task>(`/board/${ref}`, { method: "DELETE" });
  pendingFacts = () => this.json<PendingFact[]>("/memory/pending");
  approveFact = (id: number) => this.json<{ message: string }>(`/memory/pending/${id}/approve`, { method: "POST" });
  declineFact = (id: number) => this.json<void>(`/memory/pending/${id}/decline`, { method: "POST" });
  runMemoryReview = () => this.json<ReviewReport>("/memory/review/run-now", { method: "POST" });
  automations = () => this.json<Automation[]>("/automations");
  addAutomation = (a: { name: string; goal: string; hour: number | null; pre_approved: PreApproval[] }) =>
    this.json<Automation>("/automations", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(a) });
  setAutomationEnabled = (id: string, enabled: boolean) =>
    this.json<Automation>(`/automations/${id}`, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify({ enabled }) });
  runAutomation = (id: string) => this.json<{ status: string; text: string; error: string | null }>(`/automations/${id}/run`, { method: "POST" });
  deleteAutomation = (id: string) => this.json<void>(`/automations/${id}`, { method: "DELETE" });
  brief = () => this.json<{ settings: BriefSettings; history: BriefEntry[] }>("/brief");
  patchBrief = (patch: Partial<BriefSettings>) =>
    this.json<BriefSettings>("/brief", { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) });
  runBrief = () => this.json<{ status: string; text: string; error: string | null }>("/brief/run-now", { method: "POST" });
  deleteBriefEntry = (id: number) => this.json<void>(`/brief/history/${id}`, { method: "DELETE" });
  approvals = () => this.json<PendingApproval[]>("/approvals");
  vaultGraph = () => this.json<VaultGraphData>("/vault/graph");
  agentsGraph = () => this.json<AgentGraphData>("/agents/graph");
  /** Every thread's activity as small display-only events (loopback-only). Never ends until aborted. */
  live = (signal?: AbortSignal) => this.stream("/live", { signal });
  media = (kind?: string) => this.json<MediaItem[]>(`/media${kind ? `?kind=${encodeURIComponent(kind)}` : ""}`);

  /** Start a turn and stream its events. The turn keeps running server-side if this is aborted. */
  turn = (id: string, prompt: string, signal?: AbortSignal) =>
    this.stream(`/threads/${id}/turns`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ prompt }), signal });

  /** Reattach to the latest turn on a thread, replaying from event index `from`. */
  attach = (id: string, from = 0, signal?: AbortSignal) => this.stream(`/threads/${id}/events?from=${from}`, { signal });

  private async *stream(path: string, init: RequestInit): AsyncGenerator<OniEvent> {
    const r = await fetch(this.base + path, init);
    if (r.status === 409) throw new Error("A turn is already running on this thread.");
    if (!r.ok || !r.body) throw new Error(`${path} -> ${r.status}`);
    const reader = r.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      for (const ev of parser.push(decoder.decode(value, { stream: true }))) yield ev;
    }
  }
}
