import { useEffect, useState } from "react";
import { useSpaces } from "./stream/useStream";
import type { MediaItem, OniApi } from "../api";

export function Media({ api }: { api: OniApi }) {
  const [items, setItems] = useState<MediaItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { spaces } = useSpaces();
  const [space, setSpace] = useState("");
  useEffect(() => {
    let current = true;
    setItems(null);
    setError(null);
    api.media(undefined, space).then(rows => { if (current) setItems(rows); })
      .catch(e => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [api, space]);
  return (
    <>
      <select aria-label="Filter media by Space" className="mb-3 rounded border bg-card p-2" value={space} onChange={e => setSpace(e.target.value)}>
        <option value="">All Spaces</option>
        <option value="none">No space</option>
        {spaces.map(s => <option key={s.id} value={s.id}>{s.id}</option>)}
      </select>
      {error ? <div role="alert">{error}</div> : !items ? <p>Loading…</p> : !items.length ? <p>No media yet.</p> :
    <div className="media-grid">
      {items.map((m) => (
        <figure key={m.path} className="media-card">
          <figcaption>
            <span className="chip">{m.kind}</span>
            <span className="chip">{m.engine ?? "?"}</span>
          </figcaption>
          <p>{m.prompt ?? m.path.split("/").pop()}</p>
          <code>{m.path}</code>
        </figure>
      ))}
    </div>}
    </>
  );
}
