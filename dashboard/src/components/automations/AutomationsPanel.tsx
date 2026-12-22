// What Oni does by itself: the tasks you gave it a time for, then every automation, whether it is on, what it may send without asking, and how its last runs went.
import { useState } from "react";
import { Play, Plus, Send, Trash2 } from "lucide-react";
import type { Automation } from "@/api";
import { clockHour } from "@/components/Background";
import { Button, IconButton } from "@/components/ui/Button";
import { Confirm } from "@/components/ui/Dialog";
import { Switch } from "@/components/ui/Field";
import { Page } from "@/components/ui/Page";
import { Empty, Refresh, Shown, plainError } from "@/components/ui/State";
import { fetchAutomationRuns, oni, type AutomationRun } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { dayTime } from "@/lib/relativeTime";
import { InstagramMentions } from "./InstagramMentions";
import { NewAutomation } from "./NewAutomation";
import { ScheduledTasks } from "./ScheduledTasks";

const OUTCOME: Record<AutomationRun["outcome"], { text: string; tone?: string }> = { fired: { text: "Done" }, running: { text: "Running", tone: "live" }, interrupted: { text: "Cut off", tone: "bad" }, error: { text: "Failed", tone: "bad" } };
const sends = (a: Automation) => a.pre_approved.map((p) => `${p.tool === "send_email" ? "Emails" : "Messages"} ${p.recipients.join(", ")} without asking`);

export default function AutomationsPanel() {
  const panel = usePanelData<{ all: Automation[]; runs: AutomationRun[] }>(async () => { const all = await oni.automations(); return { all, runs: await fetchAutomationRuns(all) }; }, { every: 15_000 });
  const [creating, setCreating] = useState(false), [deleting, setDeleting] = useState<Automation | null>(null), [asking, setAsking] = useState<Automation | null>(null);
  const [running, setRunning] = useState<string[]>([]), [note, setNote] = useState<{ text: string; bad?: boolean } | null>(null);

  const toggle = (a: Automation) => {
    setNote(null);
    panel.set((d) => ({ ...d, all: d.all.map((x) => (x.id === a.id ? { ...x, enabled: !a.enabled } : x)) }));
    oni.setAutomationEnabled(a.id, !a.enabled).catch((e: unknown) => { setNote({ text: `${a.name} wasn't changed. ${plainError((e as Error).message)}`, bad: true }); void panel.reload(); });
  };
  const run = (a: Automation) => {
    setNote(null); setRunning((r) => [...r, a.id]);
    void oni.runAutomation(a.id)
      .then((r) => setNote(r.error ? { text: `${a.name} didn't finish. ${r.error}`, bad: true } : { text: `${a.name} is done.` }), (e: unknown) => setNote({ text: `${a.name} didn't run. ${plainError((e as Error).message)}`, bad: true }))
      .finally(() => { setRunning((r) => r.filter((x) => x !== a.id)); void panel.reload(); });
  };
  const on = panel.data?.all.filter((a) => a.enabled).length ?? 0;

  return (
    <Page title="Automations" line={panel.data && (panel.data.all.length ? `${on} of ${panel.data.all.length} automations on.` : undefined)}
          actions={<><Button kind="solid" onClick={() => setCreating(true)}><Plus aria-hidden />New automation</Button><Refresh panel={panel} /></>}>
      {note && <p className="page-note" data-tone={note.bad ? "bad" : undefined} role={note.bad ? "alert" : "status"}>{note.text}</p>}
      <ScheduledTasks />
      <InstagramMentions />
      <section className="page-section" aria-labelledby="automations-title">
      <h2 id="automations-title">Daily and on demand</h2>
      <Shown panel={panel} what="The automations" rows={3} height="10rem">{({ all, runs }) => all.length === 0 ? (
        <Empty title="No custom automations yet."><p>An automation is something you would ask Oni every day, like checking the tides before class. It runs at the hour you choose and tells your phone how it went.</p></Empty>
      ) : (
        <ul className="automations">{all.map((a) => {
          const mine = runs.filter((r) => r.automation_id === a.id).slice(0, 3), busy = running.includes(a.id) || mine[0]?.outcome === "running";
          return (
            <li key={a.id} className="card automation" data-testid="automation-row">
              <div className="automation-head"><h3>{a.name}</h3><Switch label={a.enabled ? "On" : "Off"} aria-label={`${a.name} runs by itself`} checked={a.enabled} onChange={() => toggle(a)} /></div>
              <p className="muted">{a.hour === null ? "Runs only when you press Run" : `Every day at ${clockHour(a.hour)} HKT`}</p>
              <p className="entry-text">{a.goal}</p>
              {sends(a).map((s) => <p key={s} className="automation-sends"><Send aria-hidden />{s}</p>)}
              {mine.length > 0 && (
                <table className="runs"><caption className="sr-only">Last runs</caption><tbody>{mine.map((r) => (
                  <tr key={r.id}><th scope="row"><time dateTime={r.fired_at}>{dayTime(r.fired_at)}</time></th><td><span className="badge" data-tone={OUTCOME[r.outcome].tone}>{OUTCOME[r.outcome].text}</span></td><td>{r.detail}</td></tr>
                ))}</tbody></table>
              )}
              <div className="actions"><Button busy={busy} onClick={() => (a.pre_approved.length ? setAsking(a) : run(a))}>{!busy && <Play aria-hidden />}{busy ? "Running" : "Run now"}</Button><IconButton label={`Delete ${a.name}`} onClick={() => setDeleting(a)}><Trash2 aria-hidden /></IconButton></div>
            </li>
          );
        })}</ul>
      )}</Shown>
      </section>
      {creating && <NewAutomation onClose={() => setCreating(false)} onCreate={async (body) => { await oni.addAutomation(body); void panel.reload(); }} />}
      {asking && <Confirm title={`Run ${asking.name} now?`} yes="Run it" onClose={() => setAsking(null)} onYes={() => { run(asking); }}>{sends(asking).join(". ")}.</Confirm>}
      {deleting && <Confirm title="Delete this automation?" yes="Delete automation" onClose={() => setDeleting(null)} onYes={async () => { await oni.deleteAutomation(deleting.id); panel.set((d) => ({ ...d, all: d.all.filter((x) => x.id !== deleting.id) })); }}>“{deleting.name}” stops running, and its record of past runs goes with it.</Confirm>}
    </Page>
  );
}
