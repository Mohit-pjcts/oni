// What the pages read and write, in the backend's own shapes, over the one client in api.ts.
import { OniApi, type Automation } from "@/api";

export type InterruptPayload = Record<string, unknown> & {
  action?: string;
};

export interface Attachment {
  path: string;
  mime_type: string;
  kind: "image" | "document";
  filename: string;
}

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
  onstage_entry?: OnstageEntry | null;  // the journal entry an `onstage` call produced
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

/** One rolling window of a subscription: fraction used (0..1) and when it resets (unix seconds). */
export interface LimitWindow { used: number; window_minutes: number | null; resets_at: number | null }

/** GET /cost: what is left of each subscription and credit balance (src/oni/limits.py). */
export interface Limits {
  read_at: number;
  claude: { five_hour: number | null; seven_day: number | null; status: string; resets_at: number | null; seen_at: number | null; error?: string };
  codex: { five_hour?: LimitWindow | null; weekly?: LimitWindow | null; credits?: string | null; seen_at?: number; plan?: string | null; error?: string };
  elevenlabs: { used?: number; limit?: number; left?: number; tier?: string | null; resets_at?: number | null; floor?: number; error?: string };
  runpod: { month?: string; spent?: number; cap?: number; balance?: number; spend_per_hour?: number; account_error?: string; error?: string };
}

/** GET /cost/use: what took from the limits, by kind of work, Space and model (src/oni/token_log.py). Shares are estimates. */
export interface UseCount { share: number; turns: number; fresh: number; cache_read: number; cache_write: number; output: number }
export interface UseGroup extends UseCount { name: string | null }  // null: work that belongs to no conversation
export interface EngineUse extends UseCount { cache_share: number | null; kinds: UseGroup[]; spaces: UseGroup[]; models: UseGroup[] }
export type PeriodUse = Partial<Record<"claude" | "codex", EngineUse>>;
export interface Use { since: number | null; today: PeriodUse; week: PeriodUse }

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
  space?: string | null;  // the Space it was made in
}

export interface DiaryEntry {
  date: string; // ISO (YYYY-MM-DD)
  content: string;
  created_at: string;
  updated_at: string | null;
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

// ---- the calls -------------------------------------------------------------------------------
export const oni = new OniApi();
const { json } = oni;
const iso = (unixSeconds: number) => new Date(unixSeconds * 1000).toISOString();

/** What the question card shows for an approval: the action's name and its raw input. */
export function gatePayload(data: { tool: unknown; input: unknown; reason: unknown }): InterruptPayload {
  const input = data.input && typeof data.input === "object" ? (data.input as Record<string, unknown>) : {};
  return { ...input, action: String(data.tool ?? "action").replace(/^mcp__oni__/, ""), reason: data.reason };
}

export async function uploadFile(file: File): Promise<Attachment> {
  const form = new FormData();
  form.append("file", file);
  const r = await fetch(`${oni.base}/uploads`, { method: "POST", body: form });
  if (!r.ok) throw new Error(await r.json().then((j: { detail?: string }) => j.detail ?? "").catch(() => "") || `POST /uploads -> ${r.status}`);
  return r.json() as Promise<Attachment>;
}

export const fetchStageRun = (runId: string) => json<StageRunDetail>(`/stage/runs/${encodeURIComponent(runId)}`);
export const fetchUse = () => json<Use>("/cost/use");
export const fetchLimits = (fresh = false) => json<Limits>(fresh ? "/cost?fresh=true" : "/cost");

// ---- Board: a task is addressed by its ref ---------------------------------------------------
export const fetchBoardTasks = () => json<BoardTask[]>("/board");
export const createBoardTask = (p: { column: BoardColumnId; title: string; description: string; priority: BoardPriority }) => json<BoardTask>("/board", "POST", p);
export const updateBoardTask = (ref: string, changes: Partial<Pick<BoardTask, "title" | "description" | "priority" | "column" | "position">>) => json<BoardTask>(`/board/${ref}`, "PATCH", changes);
export const deleteBoardTask = (ref: string) => json<unknown>(`/board/${ref}`, "DELETE");

// ---- Journal and Calendar (Vault notes) ------------------------------------------------------
export const fetchDiaryEntries = async () => (await json<{ entries: DiaryEntry[] }>("/diary")).entries;
export const saveDiaryEntry = (content: string, date: string) => json<DiaryEntry>("/diary", "POST", { content, date });
export const deleteDiaryEntry = (date: string) => json<unknown>(`/diary/${date}`, "DELETE");
const event = (id: string) => `/calendar/events?id=${encodeURIComponent(id)}`;
export const fetchCalendar = () => json<CalendarData>("/calendar");
export const addCalendarEvent = (e: CalendarEventInput) => json<CalendarEvent>("/calendar/events", "POST", e);
export const updateCalendarEvent = (id: string, changes: Partial<CalendarEventInput>) => json<CalendarEvent>(event(id), "PATCH", changes);
export const deleteCalendarEvent = (id: string) => json<unknown>(event(id), "DELETE");

// ---- Automations -----------------------------------------------------------------------------
export interface AutomationRun { id: string; automation_id: string; fired_at: string; outcome: "fired" | "running" | "interrupted" | "error"; detail: string }
/** The backend's run statuses. `interrupted`: cut off by a restart and not run again that day. */
const RUN_OUTCOMES: Record<string, AutomationRun["outcome"]> = { done: "fired", running: "running", interrupted: "interrupted" };
export async function fetchAutomationRuns(automations?: Automation[]): Promise<AutomationRun[]> {
  const all = automations ?? (await oni.automations());
  const runs = await Promise.all(all.map(async (a) => (await oni.automationRuns(a.id))
    .map((r, i) => ({ id: `${a.id}-${i}`, automation_id: a.id, fired_at: iso(r.started_at), outcome: RUN_OUTCOMES[r.status] ?? ("error" as const), detail: r.summary }))));
  return runs.flat().sort((x, y) => y.fired_at.localeCompare(x.fired_at));
}
