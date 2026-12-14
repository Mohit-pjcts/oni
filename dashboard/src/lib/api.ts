// The v1 dashboard's API module, answered by Oni v2. The type block below is v1's, unchanged, so every ported panel
// compiles against the shapes it was written for; the functions after it are the bridge (see the comment there).

export interface HistoryMessage {
  role: string;
  content: string;
  synthetic?: boolean;
  name?: string | null;
  surfaces?: A2UISurface[];
}

export type InterruptPayload = Record<string, unknown> & {
  action?: string;
};

export type ChatTurnResult =
  { type: "message"; content: string } | { type: "interrupt"; payload: InterruptPayload };

export interface A2UIComponent extends Record<string, unknown> {
  id?: string;
  component?: string;
}

export interface A2UISurface {
  surfaceId: string;
  components: A2UIComponent[];
  dataModel?: Record<string, string | boolean | number | string[]>;
}

export interface AgentActivityEvent {
  phase: "tool_start" | "tool_end";
  agent: string;
  tool: string;
}

export interface Attachment {
  path: string;
  mime_type: string;
  kind: "image" | "document";
  filename: string;
}

export class HistoryForbiddenError extends Error {}

export type TraceToolStatus = "ok" | "error" | "interrupted" | "pending";

export interface TraceToolEvent {
  kind: "tool";
  id: string;
  agent: string;
  name: string;
  input: unknown;
  output: string | null;
  status: TraceToolStatus;
  error?: string | null;
  delegation?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  stage_run_id?: string | null;
  surfaces?: A2UISurface[];
  extras?: Record<string, unknown>;
  children?: TraceChild[] | null;
}

export interface TraceUsage {
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens?: number | null;
  cache_creation_tokens?: number | null;
}

export interface TraceAssistantEvent {
  kind: "assistant";
  text: string;
  thinking?: string | null;
  id?: string;
  agent?: string;
  model?: string | null;
  status?: "ok" | "error";
  error?: string | null;
  started_at?: string | null;
  ended_at?: string | null;
  duration_ms?: number | null;
  usage?: TraceUsage | null;
}

export type TraceChild = TraceToolEvent | TraceAssistantEvent;

export interface TraceContextEvent {
  kind: "context";
  label: string;
  content: string;
}

export type TraceEvent = TraceAssistantEvent | TraceContextEvent | TraceToolEvent;

export interface TraceTurn {
  index: number;
  user: { content: string; synthetic?: boolean } | null;
  events: TraceEvent[];
  reply: string | null;
}

export interface HistoryTrace {
  thread_id: string;
  total_turns: number;
  turns: TraceTurn[];
}

export interface StageTaskCost {
  decisionsUsd?: number;
  helperUsd?: number;
}

export interface StageTaskSummary {
  id: string;
  agent: string;
  app: string;
  goal: string;
  status: string;
  answer?: string | null;
  exception?: { code: string; reason: string } | null;
  seconds?: number | null;
  steps?: number | null;
  cost?: StageTaskCost | number | null;
  llmCalls?: string[] | number | null;
}

export interface StageRunTotals {
  tasks: number;
  done: number;
  failed: number;
  seconds: number;
  decisionsUsd: number;
  helperUsd: number;
  decisions: number;
  actions: number;
  medianDecideMs: number;
}

export interface StageRunSummary {
  run_id: string;
  started_at: string | null;
  ended_at: string | null;
  command: string;
  brain: string | null;
  source: string | null;
  client_run_id: string | null;
  status: "finished" | "unfinished";
  totals: StageRunTotals | null;
  tasks: StageTaskSummary[];
}

export interface StageRunsPage {
  runs: StageRunSummary[];
  next: string | null;
}

export interface StageItem {
  i: number;
  id?: string;
  text?: string;
  role?: string;
  value?: string;
  state?: string;
}

export interface StageActionResult {
  ok: boolean;
  channel?: string;
  effect?: string;
  route?: string;
  error?: { code: string; detail: string };
  ms?: number;
  cli?: string;
}

export interface StageDecision {
  kind: string;
  item?: number;
  text?: string;
  kindConf?: number;
  itemConf?: number;
  gate?: number;
  backend?: string;
  model?: string;
  inputTokens?: number;
  outputTokens?: number;
  costUsd?: number;
  ms?: number;
}

export interface StageRunStartLine {
  type: "run_start";
  runId?: string;
  t?: string;
  command?: string;
  brain?: string;
  source?: string;
  clientRunId?: string;
  tasks?: StageTaskSummary[];
}

export interface StageStepLine {
  type: "step";
  runId?: string;
  t?: string;
  taskId?: string;
  agent?: string;
  step: number;
  items?: StageItem[];
  decision?: StageDecision;
  acted?: string;
  results?: StageActionResult[];
  ms?: { observe?: number; decide?: number; act?: number };
  truncated?: boolean;
}

export interface StageHelperLine {
  type: "helper";
  runId?: string;
  t?: string;
  taskId?: string;
  agent?: string;
  what: string;
  detail: string;
  costUsd?: number;
  ms?: number;
}

export interface StageTaskEndLine {
  type: "task_end";
  runId?: string;
  t?: string;
  task: StageTaskSummary;
}

export interface StageRunEndLine {
  type: "run_end";
  runId?: string;
  t?: string;
  totals?: StageRunTotals;
  tasks?: StageTaskSummary[];
}

export type StageLogLine =
  StageRunStartLine | StageStepLine | StageHelperLine | StageTaskEndLine | StageRunEndLine;

export interface StageRunDetail {
  run_id: string;
  summary: StageRunSummary;
  lines: StageLogLine[];
}

export interface OnstageStep {
  say: string;
  shapes?: number;
}

export interface OnstageEntry {
  t: string;
  question: string;
  app?: string | null;
  window?: string | null;
  steps?: OnstageStep[];
  model?: string;
  usd?: number;
  ms?: number;
  captureMs?: number;
  controls?: number;
  [key: string]: unknown;
}

export interface ThreadSummary {
  id: string;
  title: string | null;
  created_at: string;
  last_active_at: string;
  project_id?: string | null;
}

export interface CostWindow {
  run_count: number;
  total_tokens: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_cost: number;
  prompt_cost: number;
  completion_cost: number;
  stale: boolean;
  no_data: boolean;
  read_at: string | null;
}

export interface CostRateLimit {
  message: string;
  retry_after_seconds: number | null;
  reset_at: string | null;
}

export interface CostStats {
  project: string;
  windows: {
    today: CostWindow;
    week: CostWindow;
    all_time: CostWindow;
  };
  rate_limited: CostRateLimit | null;
}

export class CostSourceNotConfiguredError extends Error {}

export type BoardColumnId = "todo" | "in-progress" | "in-review" | "done";

export type BoardPriority = "high" | "medium" | "low";

export interface BoardTask {
  id: string;
  column: BoardColumnId;
  ref: string;
  priority: BoardPriority;
  title: string;
  description: string;
  position: number;
  created_at: string;
  updated_at: string;
}

export interface DiaryEntry {
  date: string; // ISO (YYYY-MM-DD)
  content: string;
  created_at: string;
  updated_at: string | null;
}

export interface Automation {
  id: string;
  name: string;
  trigger_description: string;
  target: string;
  goal: string;
  action: AutomationAction;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface AutomationRun {
  id: string;
  automation_id: string;
  fired_at: string;
  outcome: "fired" | "skipped" | "error";
  detail: string;
}



export type CalendarEventKind = "class" | "tutorial" | "study" | "exam" | "deadline";

export interface CalendarEvent {
  id: string;
  date: string; // ISO start date
  end_date: string | null; // inclusive end of a multi-day window
  title: string;
  course: string;
  kind: CalendarEventKind;
  start_time: string | null; // "HH:MM", HKT
  end_time: string | null;
  location: string | null;
  weight: string | null;
  detail: string | null; // full item text when `title` is shortened
  note: string | null; // e.g. "time not stated"
  tbc: boolean; // a real session whose time/room is not in the vault
  source: string;
}

export interface CalendarData {
  events: CalendarEvent[];
  undated: { text: string; source: string }[];
  courses: { code: string; title: string }[];
  sources: string[];
  warnings: string[];
}

export interface CalendarEventInput {
  title: string;
  date: string; // YYYY-MM-DD
  kind: CalendarEventKind;
  course?: string;
  start_time?: string | null; // HH:MM, HKT
  end_time?: string | null;
  end_date?: string | null;
  location?: string | null;
  weight?: string | null;
}

export type AutomationAction = "send_imessage" | "send_email";

// ---------------------------------------------------------------------------------------------
// The bridge. The panels in components/ are v1's, unchanged; they were written against v1's
// single-active-thread backend (POST /chat, /resume, /history). This file keeps their function
// names and shapes and answers them from Oni v2's API (threads + SSE turns + approvals). Anything
// v2 does differently is translated here, in one place, so the panels never learn the difference.
// ---------------------------------------------------------------------------------------------
import { OniApi, type OniEvent, type Task } from "@/api";

export const oni = new OniApi();
const BASE = oni.base;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(BASE + path, init);
  const route = path.split("?")[0];
  if (response.status === 403) throw new HistoryForbiddenError(`${route} is only served to the Mac it runs on (403)`);
  if (!response.ok) {
    const detail = await response.json().then((j: { detail?: unknown }) => (typeof j.detail === "string" ? j.detail : null)).catch(() => null);
    throw new Error(detail ?? `${route} failed (${response.status})`);
  }
  return response.status === 204 ? (undefined as T) : (response.json() as Promise<T>);
}
const send = <T>(method: string, path: string, body?: unknown) =>
  request<T>(path, { method, headers: body === undefined ? undefined : { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
const iso = (unixSeconds: number) => new Date(unixSeconds * 1000).toISOString();
const SHORT = (name: string) => name.replace(/^mcp__oni__/, "");

// ---- the active thread ---------------------------------------------------------------------
// v1 had one server-side "active" thread; v2's threads are addressed by id. The panels still think in terms of
// "the" thread, so the bridge remembers which one is open and tells App when a first message creates one.
const ACTIVE_KEY = "oni-active-thread";
let activeThread: string | null = null;
try { activeThread = localStorage.getItem(ACTIVE_KEY); } catch { /* storage unavailable */ }
const watchers = new Set<(id: string | null) => void>();

export function getActiveThread(): string | null { return activeThread; }
export function setActiveThreadId(id: string | null): void {
  activeThread = id;
  try { id ? localStorage.setItem(ACTIVE_KEY, id) : localStorage.removeItem(ACTIVE_KEY); } catch { /* storage unavailable */ }
  for (const w of watchers) w(id);
}
export function watchActiveThread(cb: (id: string | null) => void): () => void { watchers.add(cb); return () => void watchers.delete(cb); }

// ---- chat ----------------------------------------------------------------------------------
const ATTACHED = /\n*\[Attached files[^\]]*\]\s*$/;
const SPOKEN = /\n*\(This will be read aloud:[\s\S]*\)\s*$/;  // the voice endpoint's instruction to Oni, not Mohit's words

export async function fetchHistory(): Promise<HistoryMessage[]> {
  if (!activeThread) return [];
  const rows = await oni.messages(activeThread).catch(() => []);
  return rows.map((m) => ({ role: m.role, content: m.content.replace(ATTACHED, "").replace(SPOKEN, ""), name: null }));
}

export async function fetchThreads(): Promise<{ threads: ThreadSummary[]; activeThreadId: string }> {
  const rows = await oni.threads();
  const threads = rows.map((t) => ({ id: t.id, title: t.title, created_at: iso(t.updated_at), last_active_at: iso(t.updated_at), project_id: t.project_id }));
  return { threads, activeThreadId: activeThread ?? "" };
}
export async function createThread(title?: string): Promise<ThreadSummary> {
  const t = await oni.newThread(title ?? "New thread");
  return { id: t.id, title: t.title, created_at: iso(t.updated_at), last_active_at: iso(t.updated_at), project_id: t.project_id };
}
export const setActiveThread = async (threadId: string) => { setActiveThreadId(threadId); return { id: threadId } as ThreadSummary; };
export const renameThread = async (threadId: string, title: string) => { await oni.renameThread(threadId, title); return { id: threadId, title } as ThreadSummary; };
export async function deleteThread(threadId: string): Promise<{ activeThreadId: string }> {
  await oni.deleteThread(threadId);
  if (activeThread === threadId) setActiveThreadId(null);
  return { activeThreadId: activeThread ?? "" };
}

type Handlers = { onToken: (t: string) => void; onActivity: (e: AgentActivityEvent) => void };
interface LiveTurn { threadId: string; events: AsyncGenerator<OniEvent>; tools: Map<string, { agent: string; tool: string }>; approvalId: string | null; text: string; abort: AbortController }
let live: LiveTurn | null = null;

/** What the gate card shows for one of v2's approvals: v1's field names where they coincide, the raw input otherwise. */
export function gatePayload(data: Record<string, unknown>): InterruptPayload {
  const tool = SHORT(String(data.tool ?? "action"));
  const input = data.input && typeof data.input === "object" ? (data.input as Record<string, unknown>) : {};
  return { ...input, action: tool, reason: data.reason, voice_approvable: data.voice_approvable === true };
}

/** Reads the turn's events until it needs the user (an approval) or finishes. The stream stays open across an approval. */
async function drive(turn: LiveTurn, h: Handlers): Promise<ChatTurnResult> {
  for (;;) {
    const next = await turn.events.next();
    if (next.done) { live = null; throw new Error("the stream ended without a result"); }
    const { type, data } = next.value;
    if (type === "text") {
      const piece = String(data.text ?? "");
      if (piece) { h.onToken(turn.text ? `\n\n${piece}` : piece); turn.text += piece; }
    } else if (type === "tool_use") {
      const tool = SHORT(String(data.name ?? "tool"));
      const agent = String(data.agent ?? "oni");
      turn.tools.set(String(data.id), { agent, tool });
      h.onActivity({ phase: "tool_start", agent, tool });
    } else if (type === "tool_result") {
      const t = turn.tools.get(String(data.id));
      if (t) h.onActivity({ phase: "tool_end", ...t });
    } else if (type === "approval_request") {
      turn.approvalId = String(data.id);
      return { type: "interrupt", payload: gatePayload(data) };
    } else if (type === "result") {
      live = null;
      const text = String(data.text ?? "").trim();
      return { type: "message", content: text || turn.text.trim() || (data.is_error ? "(the turn failed)" : "Done.") };
    } else if (type === "error") {
      live = null;
      throw new Error(String(data.message ?? "the turn failed"));
    }
  }
}

/** Stop reading the current turn's stream (it keeps running on the server). Used when the user opens another thread. */
export function abandonLiveTurn(): void {
  live?.abort.abort();
  live = null;
}
/** True when this client's own chat is already showing that approval, so the app-level strip leaves it alone. */
export const ownsApproval = (id: string): boolean => live?.approvalId === id;

async function startTurn(prompt: string, attachments: string[], h: Handlers): Promise<ChatTurnResult> {
  if (live) throw new Error("A turn is already running.");
  let threadId = activeThread;
  if (!threadId) {
    threadId = (await oni.newThread(prompt.slice(0, 48) || "New thread")).id;
    setActiveThreadId(threadId);
  }
  const abort = new AbortController();
  live = { threadId, events: oni.turn(threadId, prompt, abort.signal, attachments), tools: new Map(), approvalId: null, text: "", abort };
  return drive(live, h);
}

export async function sendChat(
  message: string,
  onToken: (text: string) => void = () => {},
  _onA2UI: (surface: A2UISurface) => void = () => {},
  onActivity: (event: AgentActivityEvent) => void = () => {},
  attachments: Attachment[] = [],
): Promise<ChatTurnResult> {
  return startTurn(message, attachments.map((a) => a.path), { onToken, onActivity });
}

export async function resumeChat(
  approved: boolean,
  onToken: (text: string) => void = () => {},
  _onA2UI: (surface: A2UISurface) => void = () => {},
  onActivity: (event: AgentActivityEvent) => void = () => {},
): Promise<ChatTurnResult> {
  if (!live?.approvalId) throw new Error("Nothing is waiting for approval.");
  const turn = live;
  const id = turn.approvalId!;
  turn.approvalId = null;
  await oni.answer(id, approved);
  return drive(turn, { onToken, onActivity });
}

/** Oni's replies in v2 carry no generative UI yet, so a submitted surface just goes back as a normal message. */
export async function sendA2UIAction(
  _surfaceId: string,
  name: string,
  context: Record<string, unknown>,
  onToken: (text: string) => void = () => {},
  _onA2UI: (surface: A2UISurface) => void = () => {},
  onActivity: (event: AgentActivityEvent) => void = () => {},
): Promise<ChatTurnResult> {
  return startTurn(`Submitted "${name}": ${JSON.stringify(context)}`, [], { onToken, onActivity });
}

export async function stopChat(): Promise<{ stopped: boolean }> {
  const threadId = live?.threadId ?? activeThread;
  if (!threadId) return { stopped: false };
  return oni.stop(threadId).catch(() => ({ stopped: false }));
}

export async function uploadFile(file: File): Promise<Attachment> {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(`${BASE}/uploads`, { method: "POST", body: form });
  if (!response.ok) throw new Error(`/uploads failed (${response.status}): ${await response.text()}`);
  return response.json() as Promise<Attachment>;
}

export async function transcribeVoice(blob: Blob): Promise<string> {
  const form = new FormData();
  form.append("file", blob, `utterance.${blob.type.split("/")[1]?.split(";")[0] ?? "webm"}`);
  const response = await fetch(`${BASE}/voice/transcribe`, { method: "POST", body: form });
  if (!response.ok) throw new Error(`/voice/transcribe failed (${response.status}): ${await response.text()}`);
  return ((await response.json()) as { text: string }).text;
}

// ---- History: the Conversation trace, Stage runs and the Onstage journal ----------------------
export async function fetchHistoryTrace(threadId?: string, opts: { limit?: number; before?: number } = {}): Promise<HistoryTrace> {
  const id = threadId ?? activeThread;
  if (!id) return { thread_id: "", total_turns: 0, turns: [] };
  const params = new URLSearchParams({ thread_id: id });
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.before !== undefined) params.set("before", String(opts.before));
  return request<HistoryTrace>(`/history/trace?${params}`);
}
export async function fetchStageRuns(opts: { limit?: number; before?: string } = {}): Promise<StageRunsPage> {
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set("limit", String(opts.limit));
  if (opts.before) params.set("before", opts.before);
  return request<StageRunsPage>(`/stage/runs${params.size ? `?${params}` : ""}`);
}
export const fetchStageRun = (runId: string) => request<StageRunDetail>(`/stage/runs/${encodeURIComponent(runId)}`);
export async function fetchOnstageJournal(limit = 50): Promise<OnstageEntry[]> {
  return (await request<{ entries: OnstageEntry[] }>(`/stage/onstage?limit=${limit}`)).entries;
}

// ---- Cost ---------------------------------------------------------------------------------
export async function fetchCost(): Promise<CostStats> { return request<CostStats>("/cost"); }

// ---- Board --------------------------------------------------------------------------------
const refs = new Map<string, string>();  // task id -> ref, because v2 addresses a task by its ref
const board = (t: Task): BoardTask => {
  refs.set(t.id, t.ref);
  return { id: t.id, ref: t.ref, column: t.column as BoardColumnId, priority: t.priority as BoardPriority, title: t.title,
           description: t.description, position: t.position, created_at: t.updated_at, updated_at: t.updated_at };
};
export async function fetchBoardTasks(): Promise<BoardTask[]> { return (await oni.board()).map(board); }
export async function createBoardTask(p: { column: BoardColumnId; title: string; description?: string; priority?: BoardPriority }): Promise<BoardTask> {
  return board(await send<Task>("POST", "/board", { description: "", priority: "medium", ...p }));
}
export async function updateBoardTask(taskId: string, changes: Partial<Pick<BoardTask, "title" | "description" | "priority" | "column" | "position">>): Promise<BoardTask> {
  return board(await send<Task>("PATCH", `/board/${refs.get(taskId) ?? taskId}`, changes));
}
export async function deleteBoardTask(taskId: string): Promise<void> { await oni.deleteTask(refs.get(taskId) ?? taskId); }

// ---- Journal and Calendar (Vault notes) ----------------------------------------------------
export async function fetchDiaryEntries(): Promise<DiaryEntry[]> { return (await request<{ entries: DiaryEntry[] }>("/diary")).entries; }
export const saveDiaryEntry = (content: string, date?: string) => send<DiaryEntry>("POST", "/diary", date ? { content, date } : { content });
export async function deleteDiaryEntry(date: string): Promise<void> { await send("DELETE", `/diary/${date}`); }
export const fetchCalendar = () => request<CalendarData>("/calendar");
const calendarEdit = (method: string, id: string | null, body?: unknown) =>
  send<CalendarEvent>(method, `/calendar/events${id === null ? "" : `?id=${encodeURIComponent(id)}`}`, body);
export const addCalendarEvent = (event: CalendarEventInput) => calendarEdit("POST", null, event);
export const updateCalendarEvent = (eventId: string, changes: Partial<CalendarEventInput>) => calendarEdit("PATCH", eventId, changes);
export const deleteCalendarEvent = (eventId: string) => calendarEdit("DELETE", eventId);

// ---- Automations ---------------------------------------------------------------------------
// v2 runs an automation at an hour (HKT) or on demand, with a recipient allow-list; v1's panel describes the trigger in
// words. The words are kept as the goal's lead-in, and a clock time in them ("8am", "20:30") becomes the hour.
const hourOf = (text: string): number | null => {
  const m = /\b(\d{1,2})(?::\d{2})?\s*(am|pm)?\b/i.exec(text);
  if (!m) return null;
  let h = Number(m[1]);
  if (m[2]?.toLowerCase() === "pm" && h < 12) h += 12;
  if (m[2]?.toLowerCase() === "am" && h === 12) h = 0;
  return h >= 0 && h < 24 ? h : null;
};
interface V2Automation { id: string; name: string; goal: string; hour: number | null; pre_approved: { tool: string; recipients: string[] }[]; enabled: boolean; last_run: { started_at: number } | null }
const automation = (a: V2Automation): Automation => ({
  id: a.id, name: a.name, goal: a.goal, enabled: a.enabled,
  trigger_description: a.hour === null ? "On demand" : `Daily at ${String(a.hour).padStart(2, "0")}:00 HKT`,
  target: a.pre_approved[0]?.recipients.join(", ") ?? "",
  action: (a.pre_approved[0]?.tool === "send_email" ? "send_email" : "send_imessage") as AutomationAction,
  created_at: iso(a.last_run?.started_at ?? Date.now() / 1000), updated_at: iso(a.last_run?.started_at ?? Date.now() / 1000),
});
export async function fetchAutomations(): Promise<Automation[]> { return (await send<V2Automation[]>("GET", "/automations")).map(automation); }
export async function fetchAutomationRuns(): Promise<AutomationRun[]> {
  const all = await send<V2Automation[]>("GET", "/automations");
  const runs = await Promise.all(all.map(async (a) => (await send<{ started_at: number; status: string; summary: string }[]>("GET", `/automations/${a.id}/runs`))
    .map((r, i) => ({ id: `${a.id}-${i}`, automation_id: a.id, fired_at: iso(r.started_at), outcome: (r.status === "ok" ? "fired" : r.status === "deferred" ? "skipped" : "error") as AutomationRun["outcome"], detail: r.summary }))));
  return runs.flat().sort((x, y) => y.fired_at.localeCompare(x.fired_at));
}
export async function createAutomation(p: { name: string; trigger_description: string; target: string; goal: string; action: AutomationAction }): Promise<Automation> {
  const recipients = p.target.split(/[,;]/).map((x) => x.trim()).filter(Boolean);
  return automation(await send<V2Automation>("POST", "/automations", {
    name: p.name, goal: p.goal, hour: hourOf(p.trigger_description), pre_approved: recipients.length ? [{ tool: p.action, recipients }] : [],
  }));
}
export async function updateAutomation(id: string, changes: Partial<{ enabled: boolean; name: string; goal: string }>): Promise<Automation> {
  return automation(await send<V2Automation>("PATCH", `/automations/${id}`, changes));
}
export async function deleteAutomation(id: string): Promise<void> { await send("DELETE", `/automations/${id}`); }
