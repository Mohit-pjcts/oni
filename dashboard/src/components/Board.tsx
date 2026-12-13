import { useCallback, useEffect, useState } from "react";
import { COLUMNS, type OniApi, type Task } from "../api";

const TITLES: Record<string, string> = { todo: "To do", "in-progress": "In progress", "in-review": "In review", done: "Done" };

export function Board({ api }: { api: OniApi }) {
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  const load = useCallback(() => api.board().then(setTasks).catch((e) => setError(e.message)), [api]);
  useEffect(() => {
    void load();
    const id = setInterval(load, 4000); // Oni can edit the board mid-conversation
    return () => clearInterval(id);
  }, [load]);

  const run = (p: Promise<unknown>) => p.then(load).catch((e) => setError(e.message));

  if (error) return <div className="banner error">{error}</div>;
  if (!tasks) return <p className="empty">Loading…</p>;
  return (
    <div className="board">
      <form className="add-task" onSubmit={(e) => { e.preventDefault(); if (draft.trim()) { void run(api.addTask(draft.trim())); setDraft(""); } }}>
        <input value={draft} placeholder="Add a task (or ask Oni to)" onChange={(e) => setDraft(e.target.value)} />
        <button className="primary" disabled={!draft.trim()}>Add</button>
      </form>
      <div className="columns">
        {COLUMNS.map((col) => {
          const items = tasks.filter((t) => t.column === col);
          return (
            <section key={col} className="column" aria-label={TITLES[col]}>
              <h2>{TITLES[col]} <span className="chip">{items.length}</span></h2>
              {items.map((t) => (
                <article key={t.id} className={`card prio-${t.priority}`}>
                  <div className="card-top"><span className="chip">{t.ref}</span><span className="prio">{t.priority}</span></div>
                  <p>{t.title}</p>
                  {t.description && <small>{t.description}</small>}
                  <div className="card-actions">
                    <select aria-label={`Move ${t.ref}`} value={t.column} onChange={(e) => void run(api.patchTask(t.ref, { column: e.target.value }))}>
                      {COLUMNS.map((c) => <option key={c} value={c}>{TITLES[c]}</option>)}
                    </select>
                    <button aria-label={`Delete ${t.ref}`} onClick={() => confirm(`Delete ${t.ref}?`) && void run(api.deleteTask(t.ref))}>×</button>
                  </div>
                </article>
              ))}
            </section>
          );
        })}
      </div>
    </div>
  );
}
