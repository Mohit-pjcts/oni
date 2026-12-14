import { useEffect, useState } from "react";
import { streamApi, type Example } from "@/lib/stream";
import { spaceLabel } from "./SpaceChip";

export function SpaceSettings({ id, archived, onChange }: {
  id: string; archived: boolean; onChange: () => void;
}) {
  const [examples, setExamples] = useState<Example[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    streamApi.examples(id).then(rows => { if (active) setExamples(rows); })
      .catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [id]);
  return (
    <div className="max-h-60 overflow-y-auto p-2 text-xs">
      <strong>Learned examples · {spaceLabel(id)}</strong>
      {archived && <button className="ml-2 text-accent-signal" onClick={() => {
        streamApi.setStatus(id, "active").then(onChange).catch(e => setError(e.message));
      }}>Reopen</button>}
      {examples.map(row => (
        <div key={row.id} className="flex gap-2 border-t border-graphite/30 py-2">
          <span className="min-w-0 flex-1 break-words">{row.text}</span>
          <button onClick={() => {
            streamApi.forget(row.id).then(() => setExamples(rows => rows.filter(r => r.id !== row.id)))
              .catch(e => setError(e.message));
          }}>Forget</button>
        </div>
      ))}
      {error && <p role="alert">{error}</p>}
      {!examples.length && !error && <p>No examples yet.</p>}
    </div>
  );
}
