import { useEffect, useState } from "react";
import type { MediaItem, OniApi } from "../api";

export function Media({ api }: { api: OniApi }) {
  const [items, setItems] = useState<MediaItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.media().then(setItems).catch((e) => setError(e.message));
  }, [api]);
  if (error) return <div className="banner error">{error}</div>;
  if (!items) return <p className="empty">Loading…</p>;
  if (!items.length) return <p className="empty">Nothing generated yet. Ask Oni for an image, a voiceover or a sound effect.</p>;
  return (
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
    </div>
  );
}
