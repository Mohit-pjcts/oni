import { useMemo, type ReactNode } from "react";
import type { StageLogLine, StageRunDetail, StageRunSummary, StageTaskSummary } from "@/lib/api";
import { Disclosure } from "./Disclosure";
import { JsonBlock } from "./JsonBlock";
import { StageLineRow } from "./StageTimelineRows";
import { BADGE, formatSeconds, formatTimestamp, formatUsd } from "./format";
import {
  groupStageLines,
  llmCallCount,
  llmCallReasons,
  runCostUsd,
  runOutcome,
  runSeconds,
  runTally,
  sourceHint,
  taskCostUsd,
} from "./stageSummary";

// One Stage run: for each task what was asked, how it ended and what was done on the screen, in words. Everything Stage logged
// (models, timings, controls, raw lines) is one press away and never dropped. StageRunLoader fetches the run.

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-sm text-ink-2">{label}</dt>
      <dd className="break-words text-sm">{children}</dd>
    </div>
  );
}

// Where a run came from; the hover text spells it out.
export function SourceBadge({ source }: { source: string | null }) {
  return (
    <span title={sourceHint(source)} data-testid="stage-source">
      <span className="badge" data-tone={source === "api" ? "live" : undefined}>
        {source ?? "unknown"}
      </span>
    </span>
  );
}

function RunHeader({ summary, runLines }: { summary: StageRunSummary; runLines: StageLogLine[] }) {
  const outcome = runOutcome(summary);
  const tally = runTally(summary);
  const seconds = formatSeconds(runSeconds(summary));
  const cost = formatUsd(runCostUsd(summary));
  const totals = summary.totals;

  return (
    <div className="flex flex-col gap-3" data-testid="stage-run-header">
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 sm:grid-cols-4">
        <Fact label="Source">
          <SourceBadge source={summary.source} />
        </Fact>
        <Fact label="Brain">{summary.brain ?? "—"}</Fact>
        <Fact label="Outcome">
          <span className="badge" data-tone={BADGE[outcome.tone]}>{outcome.label}</span>{" "}
          {`${tally.done}/${tally.total} tasks done${tally.failed > 0 ? `, ${tally.failed} failed` : ""}`}
        </Fact>
        <Fact label="Cost">
          {cost ?? "—"}
          {totals && (
            <span className="text-ink-2">
              {` (decisions ${formatUsd(totals.decisionsUsd)} · helpers ${formatUsd(totals.helperUsd)})`}
            </span>
          )}
        </Fact>
        <Fact label="Started">{formatTimestamp(summary.started_at) || "—"}</Fact>
        <Fact label="Ended">{formatTimestamp(summary.ended_at) || "not recorded"}</Fact>
        <Fact label="Duration">{seconds ?? "—"}</Fact>
        {totals && (
          <Fact label="Decisions / actions">
            {`${totals.decisions} / ${totals.actions}`}
            <span className="text-ink-2">{` · median decide ${totals.medianDecideMs} ms`}</span>
          </Fact>
        )}
        <Fact label="Run">{summary.run_id}</Fact>
        {summary.client_run_id && <Fact label="Oni's run id">{summary.client_run_id}</Fact>}
      </dl>
      {runLines.length > 0 && (
        <Disclosure label="Raw run lines">
          <div className="flex flex-col gap-2">
            {runLines.map((line, index) => (
              <JsonBlock
                key={index}
                value={line}
                label={line.type}
                copyLabel={`raw ${line.type} line`}
              />
            ))}
          </div>
        </Disclosure>
      )}
    </div>
  );
}

const OUTCOMES: Record<string, string> = { done: "Done", failed: "Failed", stopped: "Stopped", unfinished: "Not finished" };

/** "Done in Numbers, 3 steps in 16.2 s, $0.005" */
function outcome(task: StageTaskSummary): string {
  const steps = typeof task.steps === "number" ? `${task.steps} ${task.steps === 1 ? "step" : "steps"}` : null;
  const seconds = formatSeconds(task.seconds);
  const how = OUTCOMES[task.status] ?? task.status;
  return [`${how} in ${task.app}`, [steps, seconds].filter(Boolean).join(" in "), formatUsd(taskCostUsd(task))].filter(Boolean).join(", ");
}

function TaskSection({ task, lines }: { task: StageTaskSummary; lines: StageLogLine[] }) {
  const did = lines.flatMap((line) => (line.type === "step" && "acted" in line && line.acted ? [String(line.acted)] : []));
  return (
    <section aria-label={task.goal} className="run-task" data-testid="stage-task">
      <h4>{task.goal}</h4>
      <p className={task.status === "failed" ? "text-alarm" : "text-ink-2"}>{outcome(task)}</p>
      {task.exception && <p className="text-alarm">{task.exception.reason}</p>}
      {did.length > 0 && <ol>{did.map((text, index) => <li key={index}>{text}</li>)}</ol>}
      {task.answer && <p className="whitespace-pre-wrap">{task.answer}</p>}
    </section>
  );
}

function TaskLog({ task, lines }: { task: StageTaskSummary; lines: StageLogLine[] }) {
  const reasons = llmCallReasons(task), calls = llmCallCount(task);
  return (
    <section aria-label={`Log of ${task.goal}`} className="flex flex-col gap-2.5" data-testid="stage-task-log">
      <p className="text-ink-2">{`${task.goal} (${task.agent})`}</p>
      {task.exception && <p className="text-alarm">{`${task.exception.code}: ${task.exception.reason}`}</p>}
      {calls > 0 && <p className="text-ink-2">{`${calls} model ${calls === 1 ? "call" : "calls"}${reasons.length ? `: ${reasons.join("; ")}` : ""}`}</p>}
      {lines.length === 0 && <p className="text-ink-2">No log lines for this task.</p>}
      {lines.map((line, index) => <StageLineRow key={index} line={line} />)}
    </section>
  );
}

export function StageRunView({ detail }: { detail: StageRunDetail }) {
  const { summary, lines } = detail;
  const grouped = useMemo(() => groupStageLines(lines, summary.tasks), [lines, summary.tasks]);
  const of = (task: StageTaskSummary) => grouped.perTask.get(task.id) ?? [];

  return (
    <div className="flex flex-col gap-4" data-testid="stage-run-view">
      {summary.tasks.length === 0 && <p>{summary.command}</p>}
      {summary.tasks.map((task) => <TaskSection key={task.id} task={task} lines={of(task)} />)}
      <Disclosure label="Full log">
        <div className="flex flex-col gap-5 pt-2">
          <RunHeader summary={summary} runLines={grouped.runLines} />
          {summary.tasks.map((task) => <TaskLog key={task.id} task={task} lines={of(task)} />)}
          {grouped.other.length > 0 && (
            <section aria-label="Other log lines" className="flex flex-col gap-2" data-testid="stage-other-lines">
              <p className="text-ink-2">Other log lines ({grouped.other.length})</p>
              {grouped.other.map((line, index) => <StageLineRow key={index} line={line} />)}
            </section>
          )}
        </div>
      </Disclosure>
    </div>
  );
}
