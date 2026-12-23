// Typed client for the Oni backend (its routes: src/oni/*_routes.py). No framework imports so it is unit-testable.

type EventType =
  | "turn_started" | "text" | "text_delta" | "thinking" | "tool_use" | "tool_result" | "approval_request"
  | "approval_resolved" | "taint" | "usage" | "result" | "error" | "engine_switch" | "phone_action" | "vault_touch" | "stage";

export interface OniEvent {
  type: EventType;
  data: Record<string, any>;
  ts: number;
}

export interface Health {
  status: string;
  engine: string;
  active_turns: string[];
  usage: { five_hour: number | null; seven_day: number | null; status: string | null; resets_at: number | null };
  /** Automations and the brief wait. */
  defer_background: boolean;
  /** Work only Claude does waits: the memory pass and the Working Logs. */
  defer_housekeeping: boolean;
  outage: Outage | null;
  /** Who answers a message sent now, and why Claude would not. */
  answering: "claude" | "codex";
  claude_blocked: "login" | "rate_limit" | null;
  codex: { available: boolean; ready: boolean; back_at: number | null };
}
/** Claude cannot run: `login` needs Mohit, `engine` clears by itself. Times are unix seconds. */
export interface Outage { kind: "login" | "engine"; since: number; message: string; next_probe_at: number }
/** What Stage, the part of Oni that uses the Mac's screen, hears and does right now (the `stage` events of /live). */
export interface StageGlance {
  phase: "off" | "idle" | "listening" | "acting" | "done" | "failed" | "stopped";
  words: string | null;  // what is being said, while the talk key is held
  run_id: string | null;
  tasks: { app: string | null; status: string; goal: string | null; now: string | null; answer: string | null }[];
  steps: string[];  // the latest few, oldest first
}
interface PreApproval { tool: string; recipients: string[] }
export interface AutomationRun { started_at: number; status: string; summary: string; thread_id: string | null }
export interface Automation { id: string; name: string; goal: string; hour: number | null; pre_approved: PreApproval[]; enabled: boolean; last_run: AutomationRun | null }
export type NewAutomation = Pick<Automation, "name" | "goal" | "hour" | "pre_approved">;
/** Something you asked Oni to do at a set time. Times are unix seconds. */
export interface ScheduledTask {
  id: string; prompt: string; run_at: number; repeat: "" | "daily" | "weekdays" | "weekly"; space: string | null;
  status: "pending" | "running" | "done" | "failed" | "missed" | "cancelled";
  last_run: number | null; last_status: string | null;
  note: string;  // why the latest run did not end well
  held: string | null;  // why a task that is due has not started
}
export interface BriefSettings { enabled: boolean; hour: number; quiet_start: number; quiet_end: number }
export interface AlertSettings { enabled: boolean; quiet_start: number; quiet_end: number; lead_minutes: number }
export interface AlertEntry { id: number; created_at: number; text: string; delivered: number; note: string }
export interface BriefEntry { id: number; created_at: number; text: string; delivered: number; note: string }
export interface PendingApproval { id: string; thread_id: string; tool: string; input: unknown; reason: string }
export interface VaultGraphData {
  version: string;
  root: string;
  nodes: { id: string; title: string; folder: string; degree: number }[];
  links: [number, number][];
}
interface AgentNodeData { id: string; kind: "supervisor" | "subagent" | "toolbox" | "tool"; label: string; group: string; doc?: string; tool_name?: string }
export interface AgentGraphData { nodes: AgentNodeData[]; links: [string, string][] }
export interface MediaItem { path: string; kind: string; prompt?: string; engine?: string; cost_usd?: number; created_at: number; space?: string }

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
    readonly base: string = import.meta.env?.VITE_ONI_SAME_ORIGIN ? "" : import.meta.env?.VITE_ONI_API ?? "http://127.0.0.1:8765",
  ) {}

  /** One request. When Oni refuses it, the error is what Oni said about it. */
  json = async <T>(path: string, method = "GET", body?: unknown): Promise<T> => {
    const r = await fetch(this.base + path, method === "GET" ? undefined : { method, ...(body === undefined ? {} : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }) });
    if (!r.ok) {
      const detail = await r.json().then((j: { detail?: unknown }) => (typeof j.detail === "string" ? j.detail : null)).catch(() => null);
      throw new Error(detail && r.status < 500 ? detail : `${method} ${path.split("?")[0]} -> ${r.status}`);
    }
    return r.status === 204 ? (undefined as T) : r.json();
  };

  health = () => this.json<Health>("/health");
  approvals = () => this.json<PendingApproval[]>("/approvals");
  answer = (approvalId: string, approved: boolean) => this.json<{ resolved: boolean }>(`/approvals/${approvalId}`, "POST", { approved });

  brief = () => this.json<{ settings: BriefSettings; history: BriefEntry[] }>("/brief");
  patchBrief = (patch: Partial<BriefSettings>) => this.json<BriefSettings>("/brief", "PATCH", patch);
  runBrief = () => this.json<{ status: string; text: string; error: string | null }>("/brief/run-now", "POST");
  deleteBriefEntry = (id: number) => this.json<void>(`/brief/history/${id}`, "DELETE");
  alerts = () => this.json<{ settings: AlertSettings; history: AlertEntry[] }>("/alerts");
  patchAlerts = (patch: Partial<AlertSettings>) => this.json<AlertSettings>("/alerts", "PATCH", patch);
  checkAlerts = () => this.json<{ status: string; items?: number; lines?: number; error?: string }>("/alerts/check-now", "POST");
  clearAlerts = () => this.json<void>("/alerts/history", "DELETE");

  automations = () => this.json<Automation[]>("/automations");
  addAutomation = (a: NewAutomation) => this.json<Automation>("/automations", "POST", a);
  setAutomationEnabled = (id: string, enabled: boolean) => this.json<Automation>(`/automations/${id}`, "PATCH", { enabled });
  runAutomation = (id: string) => this.json<{ status: string; text: string; error: string | null }>(`/automations/${id}/run`, "POST");
  automationRuns = (id: string) => this.json<AutomationRun[]>(`/automations/${id}/runs`);
  deleteAutomation = (id: string) => this.json<void>(`/automations/${id}`, "DELETE");

  tasks = () => this.json<{ pending: ScheduledTask[]; running: ScheduledTask[]; past: ScheduledTask[] }>("/tasks");
  cancelTask = (id: string) => this.json<ScheduledTask>(`/tasks/${id}`, "DELETE");

  voiceSession = () => this.json<{ signed_url: string; credits_left: number }>("/voice/session");
  voiceCredits = () => this.json<{ credits_left: number; floor: number; low: boolean }>("/voice/credits");
  voiceAsk = (request: string) => this.json<{ text: string }>("/voice/ask", "POST", { request });

  vaultGraph = () => this.json<VaultGraphData>("/vault/graph");
  agentsGraph = () => this.json<AgentGraphData>("/agents/graph");
  media = (space?: string) => this.json<MediaItem[]>(`/media${space ? `?space=${encodeURIComponent(space)}` : ""}`);
  /** Where the file itself is served, to this Mac only. */
  mediaFile = (path: string) => `${this.base}/media/file?path=${encodeURIComponent(path)}`;
  stopStage = () => this.json<{ stopped: boolean }>("/stage/stop", "POST");
  /** Every turn's activity as small display-only events (loopback-only). Never ends until aborted. */
  live = (signal?: AbortSignal) => this.stream("/live", { signal });

  private async *stream(path: string, init: RequestInit): AsyncGenerator<OniEvent> {
    const r = await fetch(this.base + path, init);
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
