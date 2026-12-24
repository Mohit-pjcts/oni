// Shared types for the multi-agent engine.

/** Cua Driver colours a session cursor by the "-N" suffix of its label (palette slot N). */
export const AGENT_NAMES = ["Mint-3", "Red-7", "Blue-9", "Amber-4", "Purple-1", "Cyan-5", "Pink-2", "Lime-8", "Magenta-6"] as const;
export const AGENT_COLOURS: Record<string, string> = {
  "Purple-1": "#a259ff", "Pink-2": "#ff5fa2", "Mint-3": "#2bb39a", "Amber-4": "#f5a623", "Cyan-5": "#22c3e6",
  "Magenta-6": "#d63bd6", "Red-7": "#ff4d4f", "Lime-8": "#8fd400", "Blue-9": "#3b82f6",
};
export type AgentName = string;
export type Channel = "ax" | "synthetic" | "pixel" | "foreground";

export interface Rect { x: number; y: number; w: number; h: number }
export interface WindowRef { pid: number; windowId: number; app: string; title: string }
export interface WindowRaw {
  app_name: string; title: string; pid: number; window_id: number;
  bounds: { x: number; y: number; width: number; height: number };
  is_on_screen?: boolean; on_current_space?: boolean | null;
  /** the Spaces (desktops) the window belongs to: empty or missing for a minimised or hidden window, which is on none */
  space_ids?: number[] | null;
}
/**
 * whether an agent can work in this window: on screen, or on another Space (desktop, including a full-screen app's own).
 * Cua reads and acts in a window on another Space by its window id, in the background (measured: Calculator on another
 * Space computed 7 x 6 = 42 with no Space switch). A minimised or hidden window is on no Space, so it stays out.
 */
export const isWorkable = (w: Pick<WindowRaw, "is_on_screen" | "on_current_space" | "space_ids">): boolean =>
  w.is_on_screen !== false || (w.on_current_space === false && (w.space_ids?.length ?? 0) > 0);
export interface AppInfo { name: string; bundle_id: string; running: boolean; pid?: number }

export interface AxElement {
  index: number; parent?: number; depth: number; token?: string; role: string;
  label?: string; value?: string; frame?: Rect; actions: string[];
  /** what the browser calls it, where that says less than `role` (a number field is an AXIncrementor) */
  native?: string;
}
export interface Observation {
  agent: AgentName; window: WindowRef; elements: AxElement[]; truncated: boolean; degraded?: string; ms: number;
  /** Cua's markdown rendering of the tree: the only place non-actionable text (e.g. Calculator's display) appears */
  markdown?: string;
}

export type DriverErrorCode =
  | "permissions_pending" | "session_ended" | "stale_element_token" | "keyboard_ambiguity"
  | "minimized_or_hidden" | "background_unavailable" | "outside_window" | "refused" | "timeout" | "other";

export interface ActionResult {
  /** not refused and no error. It NEVER means "it worked": the next observation (and the verifier) decide that */
  ok: boolean; effect?: string; route?: string; channel: Channel;
  error?: { code: DriverErrorCode; detail: string }; ms: number; cli: string;
}

export interface Driver {
  ensureSession(agent: AgentName): Promise<void>;
  listWindows(): Promise<{ windows: WindowRaw[] }>;
  /** fresh: read the list again now (it is remembered for speed) */
  listApps(fresh?: boolean): Promise<AppInfo[]>;
  launchApp(agent: AgentName, bundleId: string, urls?: string[], opts?: { newInstance?: boolean; args?: string[] }): Promise<{ pid: number }>;
  /** optional: hand web addresses straight to a browser, ~0.1 s where Cua's launch takes 4-9 s (measured). A Chromium browser
   *  comes to the front when it gets one, so openUrl uses this only when that disturbs nobody */
  openQuick?(bundleId: string, urls: string[]): Promise<void>;
  /** optional: a browser page that reads as empty although it has loaded, made readable again (see wakePage) */
  wakePage?(app: string, title: string): Promise<boolean>;
  /** optional: this window is Oni's own. Often it was never in view, and then only the native helper can read it */
  own?(windowId: number): void;
  /** optional: close a drop-down menu that still hangs a Chromium browser. true: it answers */
  closeMenu?(agent: AgentName, w: WindowRef, app: string): Promise<boolean>;
  observe(agent: AgentName, w: WindowRef, opts?: { timeoutMs?: number; maxDepth?: number; /** always through Cua */ exact?: boolean }): Promise<Observation>;
  /** foreground=true briefly fronts the window for the click (Cua's delivery_mode): the fallback when a background click is refused or lands nowhere */
  click(agent: AgentName, w: WindowRef, token: string, foreground?: boolean): Promise<ActionResult>;
  /** optional: where a link of a web page leads, and the address of that page */
  linkOf?(w: WindowRef, token: string): Promise<{ url?: string; page?: string } | undefined>;
  /** optional: a key chord ("cmd","shift","g"). Foreground fronts the window briefly, which native menu key-equivalents need */
  hotkey?(agent: AgentName, w: WindowRef, keys: string[], token?: string, foreground?: boolean): Promise<ActionResult>;
  /** optional: a real click at a control's screen position (screen points). Last resort for surfaces accessibility cannot address: a separate Save panel window */
  clickAtFrame?(agent: AgentName, frame: Rect, count?: number): Promise<ActionResult>;
  /** foreground=true briefly brings the window to the front (counted and shown): the fallback when background input is refused */
  typeText(agent: AgentName, w: WindowRef, token: string, text: string, foreground?: boolean, /** instead of what the field holds (only text that may go) */ replace?: boolean): Promise<ActionResult>;
  pressKey(agent: AgentName, w: WindowRef, key: "escape" | "tab" | "return", token?: string, foreground?: boolean): Promise<ActionResult>;
  scroll(agent: AgentName, w: WindowRef, direction: "up" | "down", token?: string): Promise<ActionResult>;
  /** AXConfirm on a field: "press Enter" without the keyboard (works when keys are refused) */
  confirm(agent: AgentName, w: WindowRef, token: string): Promise<ActionResult>;
  setValue(agent: AgentName, w: WindowRef, token: string, value: string): Promise<ActionResult>;
  /** put text on the clipboard and Cmd+V it into the field (optional: drivers without a clipboard skip it) */
  paste?(agent: AgentName, w: WindowRef, token: string | undefined, text: string, foreground?: boolean): Promise<ActionResult>;
  /** optional: a picture of this one window (not the screen), saved to a temporary PNG the caller deletes */
  windowPicture?(agent: AgentName, w: WindowRef): Promise<string | undefined>;
  endSession(agent: AgentName): Promise<void>;
}

// ---------- perception + decision ----------

export interface Item {
  i: number; id: string; text: string; role: string; token?: string; value?: string;
  state: "empty" | "filled" | "selected" | "unselected" | "n/a";
  actions?: string[];
  /** a text field that shows only its own prompt (its label as its value): it holds nothing, so its value is "" and its state "empty" */
  placeholder?: boolean;
}

export interface Facts {
  goal: string;
  app: string;
  screenText: string[];
  previousActions: string[];
  alreadyTriedHere: string[];
  /** set when the verifier said "not achieved yet" */
  notDoneReason?: string;
  /** the LLM's one-off plan for this task, and how far along it we are */
  plan?: PlanStep[];
  planPos?: number;
}

export interface PlanStep {
  action: "click" | "type" | "press_enter" | "press_escape" | "scroll_down" | "scroll_up" | "open_url" | "make_folder" | "move_file" | "sort_into" | "save_as" | "pick_city" | "hotkey" | "save_dialog" | "choose" | "wait" | "open_app";
  target?: string;
  text?: string;
}
export const stepText = (s: PlanStep) => `${s.action.replace("_", " ")}${s.target ? ` '${s.target}'` : ""}${s.text !== undefined ? ` with text "${s.text}"` : ""}`;

export const KINDS = ["click", "type_text", "press_enter", "press_escape", "scroll_down", "scroll_up", "wait", "done", "none"] as const;
export type Kind = (typeof KINDS)[number];

/** who chose a step that code did not. Run logs from before 24 Dec 2026 say "jev" (a paid classifier) or "llm" */
export type BrainKind = "oni";

export interface Decision {
  kind: Kind;
  item?: number;
  text?: string;
  kindP?: Record<string, number>;
  itemP?: Record<string, number>;
  kindConf: number;
  itemConf?: number;
  /** the number compared with the gate */
  gate: number;
  backend: BrainKind | "replay" | "code";
  model: string;
  /** only in older run logs */
  inputTokens?: number;
  outputTokens?: number;
  costUsd: number;
  ms: number;
}

export interface Choice { choice: string; confidence: number; probs?: Record<string, number>; costUsd: number; ms: number }

export interface Brain {
  readonly kind: BrainKind;
  classify(facts: Facts, items: Item[]): Promise<Decision>;
  /** one typed question (e.g. "which folder does this file belong in?") */
  choose?(question: string, options: Record<string, string>, state: object): Promise<Choice>;
}

/** free-text and verification helpers (an LLM, called only when needed) */
export interface Helper {
  plan(goal: string, app: string, screenText: string[], items: Item[], why?: string, files?: string[]): Promise<{ steps: PlanStep[]; costUsd: number; ms: number }>;
  /** optional: remember a plan that led to a verified success */
  remember?(app: string, goal: string, steps: PlanStep[]): void;
  /** optional: where the last plan came from */
  lastSource?: string;
  writeText(goal: string, field: Item, screenText: string[], previous: string[]): Promise<{ text: string; costUsd: number; ms: number; llm?: boolean }>;
  /** before = the screen text when the task started: evidence that was already there does not count for tasks that DO something */
  verify(goal: string, screenText: string[], items: Item[], before?: string[], opts?: { acted?: boolean }): Promise<{ achieved: boolean; answer: string; reason: string; costUsd: number; ms: number; llm?: boolean }>;
  /** optional: one call per screen that plans, checks and answers (src/pilot.ts); without it the older per-step path runs */
  pilot?(i: import("./pilot.ts").PilotInput): Promise<import("./pilot.ts").PilotTurn>;
  /** true if this helper can plan again when the loop is stuck */
  canEscalate?: boolean;
  /** optional: read the answer to a question off ONE picture of the agent's own window, for apps that draw their content
   * without accessibility (App Store's results). Read only: nothing is ever clicked from a picture */
  readPicture?(goal: string, png: string): Promise<{ found: boolean; answer: string; costUsd: number; ms: number }>;
}

// ---------- tasks ----------

export type ExceptionCode =
  | "no_app" | "window_lost" | "low_confidence" | "stalled" | "step_limit"
  | "driver_refused" | "not_achieved" | "stopped" | "error" | "control_missing" | "needs_front";

export interface Task {
  id: string;
  agent: AgentName;
  app: string;
  bundleId?: string;
  goal: string;
  brain: BrainKind;
  status: "queued" | "running" | "done" | "failed";
  answer?: string;
  exception?: { code: ExceptionCode; reason: string };
  steps: number;
  seconds: number;
  cost: { decisionsUsd: number; helperUsd: number };
  plan?: PlanStep[];
  counts: { decisions: number; actions: number; helperCalls: number; gated: number; foreground: number; scripted: number };
  /** every LLM call this task needed, with the reason (empty = done by code alone) */
  llmCalls: string[];
  decideMs: number[];
  now?: string;
  /** a message this task sends: to whom, and its exact words. Given by Oni, so neither is read out of the goal's sentence */
  message?: { to: string; text: string };
  /** the page or folder the task was started on: it is open already, so a plan never starts by searching the web for it */
  startUrl?: string;
  /** the window the agent works in (for the live preview in its widget) */
  windowId?: number;
}

export interface RunTotals {
  tasks: number; done: number; failed: number; seconds: number;
  decisionsUsd: number; helperUsd: number; decisions: number; actions: number;
  medianDecideMs: number;
}

export type LogLine =
  // source: who started the run ("api" = Oni, "hotkey", "panel"); clientRunId: the caller's own id for it (Oni sends its
  // tool-call id). Both optional: logs from before they existed lack them. Oni's History panel reads them (src/oni/stage_history.py)
  | { type: "run_start"; runId: string; t: string; command: string; brain: BrainKind; tasks: Task[]; source?: string; clientRunId?: string }
  | {
      type: "step"; runId: string; t: string; taskId: string; agent: AgentName; step: number;
      items: Item[]; decision: Decision; acted: string; results: ActionResult[];
      ms: { observe: number; decide: number; act: number }; truncated?: boolean;
    }
  | { type: "wait"; runId: string; t: string; taskId: string; agent: AgentName; ms: number; looks: string[] }
  | { type: "helper"; runId: string; t: string; taskId: string; agent: AgentName; what: "plan" | "write" | "verify"; detail: string; costUsd: number; ms: number; /** the model was asked this long before the page had settled (ms) */ ahead?: number }
  | { type: "task_end"; runId: string; t: string; task: Task }
  | { type: "run_end"; runId: string; t: string; totals: RunTotals; tasks: Task[] };

export interface Logger { write(line: LogLine): void }
