// What took from the limits: Oni's own work, by kind and by Space (src/oni/token_log.py). The plans only ever say what share of
// a window is gone, so the shares here are of Oni's use, they are estimates, and the page says both.
import { useState } from "react";
import { fetchUse, type EngineUse, type Use, type UseGroup } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { Shown } from "@/components/ui/State";

/** What each kind of work is called, and what one turn of it is. */
const KIND: Record<string, [name: string, one: string, many: string]> = {
  chat: ["Chat", "message", "messages"], talk: ["Talk", "message", "messages"], phone: ["Phone", "message", "messages"], terminal: ["Terminal chat", "message", "messages"],
  scheduled: ["Scheduled tasks", "run", "runs"], automation: ["Automations", "run", "runs"], brief: ["The daily brief", "run", "runs"],
  stage: ["Stage's steps", "question", "questions"], sweep: ["Memory passes", "run", "runs"], working_log: ["Working Logs", "update", "updates"], filing: ["Choosing a Space", "message", "messages"], check: ["Outage checks", "check", "checks"],
};
const PERIODS = [["today", "Today"], ["week", "Last 7 days"]] as const;
const ENGINE = { claude: "Claude", codex: "Codex" } as const;
const SHOWN = 6;

const kindName = (id: string | null) => KIND[id ?? ""]?.[0] ?? "Other work";
const spaceName = (id: string | null) => (id === null ? "Background work" : id === "none" ? "No Space" : id);
export const percent = (share: number) => (share > 0 && share < 0.01 ? "<1%" : `${Math.round(share * 100)}%`);
const count = (n: number) => n.toLocaleString("en-GB");
const turns = (g: UseGroup) => { const [, one, many] = KIND[g.name ?? ""] ?? ["", "turn", "turns"]; return `${count(g.turns)} ${g.turns === 1 ? one : many}`; };

/** The first rows by name, the rest as one, so a long tail stays readable. */
export function top(groups: UseGroup[], shown = SHOWN): { rows: UseGroup[]; rest: number; restShare: number } {
  const rest = groups.length > shown ? groups.slice(shown - 1) : [];
  return { rows: rest.length ? groups.slice(0, shown - 1) : groups, rest: rest.length, restShare: rest.reduce((sum, g) => sum + g.share, 0) };
}

/** The one thing to know, in words. */
export function said(use: EngineUse, engine: string, when: string): string {
  const [kind] = use.kinds, space = use.spaces.find((s) => s.name !== null);
  const parts = [use.kinds.length === 1 ? `Oni used ${engine} for one thing ${when}: ${kindName(kind.name)}, with ${turns(kind)}.`
    : `${kindName(kind.name)} used the most ${when}: about ${percent(kind.share)} of what Oni took from ${engine}, with ${turns(kind)}.`];
  if (space && space.share >= 0.05) parts.push(space.name === "none" ? `About ${percent(space.share)} went to messages in no Space.` : `The Space that used the most is ${space.name}, with about ${percent(space.share)}.`);
  return parts.join(" ");
}

function Bars({ title, groups, name, detail }: { title: string; groups: UseGroup[]; name: (id: string | null) => string; detail: (g: UseGroup) => string }) {
  const { rows, rest, restShare } = top(groups);
  const row = (key: string, label: string, small: string, share: number) => (
    <li key={key} className="use-row"><span>{label}<small>{small}</small></span><i aria-hidden><i style={{ width: `${share * 100}%` }} /></i><b>{percent(share)}</b></li>
  );
  return <section aria-label={title}><h3>{title}</h3><ul>{rows.map((g) => row(g.name ?? "-", name(g.name), detail(g), g.share))}{rest > 0 && row("rest", `${rest} others`, "together", restShare)}</ul></section>;
}

function Numbers({ use }: { use: EngineUse }) {
  const groups: [string, UseGroup[], (id: string | null) => string][] = [["Kind of work", use.kinds, kindName], ["Space", use.spaces, spaceName], ["Model", use.models, (id) => id ?? ""]];
  return (
    <details className="fold-section">
      <summary>Show the tokens</summary>
      <div className="table-scroll">
        {groups.map(([title, rows, name]) => (
          <table key={title} className="use-table">
            <thead><tr>{[title, "Turns", "New input", "Read from cache", "Written to cache", "Output"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
            <tbody>{rows.map((g) => <tr key={g.name ?? "-"}><th scope="row">{name(g.name)}</th>{[g.turns, g.fresh, g.cache_read, g.cache_write, g.output].map((n, i) => <td key={i}>{count(n)}</td>)}</tr>)}</tbody>
          </table>
        ))}
      </div>
    </details>
  );
}

function Engine({ id, use, when, alone }: { id: keyof typeof ENGINE; use: EngineUse; when: string; alone: boolean }) {
  const plain = (g: UseGroup) => `${count(g.turns)} ${g.turns === 1 ? "turn" : "turns"}`;
  return <>
    {!alone && <h3>{ENGINE[id]}</h3>}
    <p className="use-said" data-testid={`use-said-${id}`}>{said(use, ENGINE[id], when)}</p>
    <div className="use-pair">
      <Bars title="By kind of work" groups={use.kinds} name={kindName} detail={turns} />
      <Bars title="By Space" groups={use.spaces} name={spaceName} detail={plain} />
    </div>
    {use.cache_share !== null && <p>{percent(use.cache_share)} of what {ENGINE[id]} read came from its cache, which takes much less than reading it anew.</p>}
    <Numbers use={use} />
  </>;
}

export function WhatUsedIt() {
  const panel = usePanelData<Use>(fetchUse, { every: 60_000 });
  const [period, setPeriod] = useState<"today" | "week">("today");
  const when = period === "today" ? "today" : "in the last 7 days";
  return (
    <section className="use" aria-labelledby="use-title" data-testid="cost-use">
      <div className="use-head">
        <h2 id="use-title">What used it</h2>
        <div role="group" aria-label="Period">{PERIODS.map(([id, label]) => <button key={id} type="button" className="filter" aria-pressed={period === id} onClick={() => setPeriod(id)}>{label}</button>)}</div>
      </div>
      <Shown panel={panel} what="What used the limits" rows={2} height="8rem">{(use) => {
        const engines = (["claude", "codex"] as const).filter((id) => use[period][id]);
        const began = use.since && new Date(use.since * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "long" });
        return <>
          {engines.map((id) => <Engine key={id} id={id} use={use[period][id]!} when={when} alone={engines.length === 1 && id === "claude"} />)}
          {!engines.length && <p className="use-said">{use.since ? `Oni has used nothing ${when}.` : "Nothing is counted yet. This fills in with Oni's next turn."}</p>}
          <p className="muted source-line">These shares are estimates. The plans only tell how full a window is, not what filled it, so Oni weighs its own tokens the way public prices do: output counts most, cached text least. What you use outside Oni, such as Claude Code, takes from the same windows and isn't in here.{began && ` Counted since ${began}.`}</p>
        </>;
      }}</Shown>
    </section>
  );
}
