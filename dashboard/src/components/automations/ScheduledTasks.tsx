// What you asked Oni to do at a set time: what is still to come, soonest first, with a way to cancel, and what became of the rest.
// New ones are made by asking ("call the dentist's number out to me at one"), so there is no form here.
import { useState } from "react";
import type { ScheduledTask } from "@/api";
import { Confirm } from "@/components/ui/Dialog";
import { Shown } from "@/components/ui/State";
import { oni } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { dayTime } from "@/lib/relativeTime";
import { taskTitle } from "../stream/say";

const REPEAT: Record<ScheduledTask["repeat"], string> = { "": "", daily: "every day", weekdays: "on weekdays", weekly: "every week" };
const ENDED: Record<string, { text: string; tone?: string }> = { done: { text: "Done" }, failed: { text: "Failed", tone: "bad" }, missed: { text: "Missed", tone: "care" }, cancelled: { text: "Cancelled" } };

/** Oni's own note about a run, said to you instead of about you. */
const toYou = (note: string) => note.replace(/\bMohit\b/g, "you").replace(/^./, (c) => c.toUpperCase());

function Row({ task, onCancel }: { task: ScheduledTask; onCancel?: () => void }) {
  const [full, setFull] = useState(false);
  const title = taskTitle(task.prompt), cut = title !== task.prompt.trim(), over = !["pending", "running"].includes(task.status);
  const end = ENDED[task.status], last = task.last_status && !over ? ENDED[task.last_status] : undefined, when = over ? task.last_run ?? task.run_at : task.run_at;
  const about = [REPEAT[task.repeat], task.space && `in ${task.space}`].filter(Boolean).join(", ");
  return (
    <li className="sched" data-testid="scheduled-task" data-status={task.status}>
      <time dateTime={new Date(when * 1000).toISOString()}>{dayTime(when)}</time>
      <div>
        <p><strong>{title}</strong>{cut && <button type="button" className="link" aria-expanded={full} onClick={() => setFull((f) => !f)}>{full ? "Hide instructions" : "Instructions"}</button>}</p>
        {full && <p className="entry-text">{task.prompt}</p>}
        {about && <p className="muted">{about.replace(/^./, (c) => c.toUpperCase())}</p>}
        {over && task.note && <p className="muted">{toYou(task.note)}</p>}
        {task.held && <p className="text-caution">Due, but waiting: {task.held}</p>}
        {last?.tone && <p className="text-caution">Last time it {task.last_status === "missed" ? "was missed" : "failed"}{task.note && `: ${task.note}`}</p>}
      </div>
      {over ? <span className="badge" data-tone={end?.tone}>{end?.text ?? task.status}</span>
        : <span className="sched-end">{task.status === "running" && <span className="badge" data-tone="live">Running</span>}{onCancel && <button type="button" className="link" aria-label={`Cancel: ${title}`} onClick={onCancel}>Cancel</button>}</span>}
    </li>
  );
}

export function ScheduledTasks() {
  const panel = usePanelData(oni.tasks, { every: 15_000 });
  const [cancelling, setCancelling] = useState<ScheduledTask | null>(null);
  return (
    <section className="page-section" aria-labelledby="scheduled-title">
      <h2 id="scheduled-title">Scheduled tasks</h2>
      <Shown panel={panel} what="The scheduled tasks" rows={1} height="9rem">{({ pending, running, past }) => <>
        {pending.length + running.length === 0
          ? <p className="muted">Nothing is waiting. Ask in Chat, for example “remind me at one to call the dentist”, and it shows up here.</p>
          : <ul className="card tasks">
              {/* One that runs and does not repeat is stopped where it works, in Chat. */}
              {running.map((t) => <Row key={t.id} task={t} onCancel={t.repeat ? () => setCancelling(t) : undefined} />)}
              {pending.map((t) => <Row key={t.id} task={t} onCancel={() => setCancelling(t)} />)}
            </ul>}
        {past.length > 0 && <details className="fold-section"><summary>Past tasks ({past.length})</summary><ul className="card tasks">{past.map((t) => <Row key={t.id} task={t} />)}</ul></details>}
      </>}</Shown>
      {cancelling && (
        <Confirm title="Cancel this task?" yes="Cancel task" onClose={() => setCancelling(null)} onYes={async () => { await oni.cancelTask(cancelling.id); await panel.reload(); }}>
          “{taskTitle(cancelling.prompt)}” {cancelling.status === "running" ? "finishes this run and does not come back." : cancelling.repeat ? `won't run again. The next time would have been ${dayTime(cancelling.run_at).replace(/^(To|Yes)/, (d) => d.toLowerCase())}.` : `won't run ${dayTime(cancelling.run_at).replace(/^(To|Yes)/, (d) => d.toLowerCase())}.`}
        </Confirm>
      )}
    </section>
  );
}
