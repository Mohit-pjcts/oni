import { useCallback, useEffect, useState } from "react";
import type { OniApi, TraceStep, TurnSummary, TurnTrace } from "../api";
import { fmtDuration, inputOneLiner, toolLabel, turnFlags } from "../history";

/** What Oni actually did on each turn: every tool call with its input, result and time. Loopback-only on the backend. */
export function History({ api }: { api: OniApi }) {
  const [turns, setTurns] = useState<TurnSummary[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [trace, setTrace] = useState<TurnTrace | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setTurns(await api.historyTurns()); setErr(null); } catch (e) { setErr((e as Error).message); }
  }, [api]);
  useEffect(() => { void load(); }, [load]);

  const pick = async (id: string) => {
    if (open === id) { setOpen(null); setTrace(null); return; }
    setOpen(id); setTrace(null);
    try { setTrace(await api.historyTrace(id)); } catch (e) { setErr((e as Error).message); }
  };

  return (
    <div className="history">
      {err && <div className="banner error">{err === "GET /history/turns -> 403" ? "History is only available on this Mac, not over the network." : err}</div>}
      <div className="row"><p className="muted">Newest first. Each turn lists the tools Oni called, what it sent and what came back.</p><button onClick={() => void load()}>Refresh</button></div>
      {turns && turns.length === 0 && <p className="empty">No turns recorded yet. Send a message in Chat and it will show up here.</p>}
      <ul className="facts">
        {turns?.map((t) => (
          <li key={t.turn_id} className="card">
            <button className="turn-head" onClick={() => void pick(t.turn_id)} aria-expanded={open === t.turn_id}>
              <span className="turn-title">{t.prompt || "(no prompt)"}</span>
              <small>{t.thread_title} · {new Date(t.started_at * 1000).toLocaleString()} · {fmtDuration(t.duration_s)} · {t.tools} tool{t.tools === 1 ? "" : "s"}{t.cost_usd != null ? ` · $${t.cost_usd.toFixed(3)} est.` : ""}</small>
              <span className="flags">{turnFlags(t).map((f) => <span key={f.text} className={`flag ${f.tone}`}>{f.text}</span>)}</span>
            </button>
            {open === t.turn_id && (trace ? <Steps steps={trace.steps} error={trace.summary.error} /> : <small>Loading…</small>)}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Steps({ steps, error }: { steps: TraceStep[]; error: string | null }) {
  return (
    <ol className="steps">
      {steps.map((s, i) => <Step key={i} s={s} />)}
      {error && <li className="step"><span className="flag bad">error</span> {error}</li>}
    </ol>
  );
}

function Step({ s }: { s: TraceStep }) {
  if (s.type === "tool_use") {
    const failed = s.result?.ok === false;
    return (
      <li className="step">
        <details>
          <summary>
            <code>{toolLabel(String(s.data.name))}</code>{s.data.agent ? <span className="flag">{String(s.data.agent)}</span> : null}
            <span className={`flag ${s.result == null ? "warn" : failed ? "bad" : "ok"}`}>{s.result == null ? "no result" : failed ? "failed" : "ok"}</span>
            {s.result && <small> {fmtDuration(s.result.took_s)}</small>} <small className="muted">{inputOneLiner(s.data.input)}</small>
          </summary>
          <pre>{JSON.stringify(s.data.input, null, 2)}</pre>
          {s.result?.preview != null && <pre className="out">{s.result.preview}</pre>}
        </details>
      </li>
    );
  }
  if (s.type === "prompt") return <li className="step"><small>you</small> {String(s.data.text)}</li>;
  if (s.type === "text") return <li className="step"><small>oni</small> {String(s.data.text).slice(0, 400)}</li>;
  if (s.type === "taint") return <li className="step"><span className="flag warn">tainted</span> {String(s.data.tool)}: {String(s.data.reason)}</li>;
  if (s.type === "approval_request") return <li className="step"><span className="flag warn">approval asked</span> {toolLabel(String(s.data.tool))}: {inputOneLiner(s.data.input)}</li>;
  if (s.type === "approval_resolved") return <li className="step"><span className={`flag ${s.data.approved ? "ok" : "bad"}`}>{s.data.approved ? "approved" : "declined"}</span></li>;
  if (s.type === "engine_switch") return <li className="step"><span className="flag warn">engine</span> {String(s.data.from)} → {String(s.data.to)}: {String(s.data.reason)}</li>;
  return null;
}
