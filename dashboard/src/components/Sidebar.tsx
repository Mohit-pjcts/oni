import type { Thread } from "../api";

export function Sidebar({ threads, active, onSelect, onNew, onDelete }: {
  threads: Thread[]; active: string | null; onSelect: (id: string) => void; onNew: () => void; onDelete: (id: string) => void;
}) {
  return (
    <aside className="sidebar">
      <button className="primary new" onClick={onNew}>New thread</button>
      <ul>
        {threads.map((t) => (
          <li key={t.id} className={t.id === active ? "active" : ""}>
            <button className="thread" onClick={() => onSelect(t.id)}>
              {t.running && <span className="dot running" title="running" />}
              {t.title}
            </button>
            <button className="del" aria-label={`Delete ${t.title}`} disabled={t.running} onClick={() => confirm(`Delete "${t.title}"?`) && onDelete(t.id)}>×</button>
          </li>
        ))}
      </ul>
    </aside>
  );
}
