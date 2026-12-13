import { useCallback, useEffect, useState } from "react";
import type { OniApi, PendingFact } from "../api";

/** The review queue: Oni proposes durable facts from your own messages; nothing is saved until you approve. */
export function Memory({ api }: { api: OniApi }) {
  const [facts, setFacts] = useState<PendingFact[] | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api.pendingFacts().then(setFacts).catch((e) => setNote(e.message)), [api]);
  useEffect(() => { void load(); }, [load]);

  const decide = (p: Promise<unknown>) => p.then(load).catch((e) => setNote(e.message));
  const review = async () => {
    setBusy(true);
    try {
      const r = await api.runMemoryReview();
      setNote(r.deferred ? "Subscription is busy; review deferred." : `Scanned ${r.threads_scanned} thread(s), ${r.proposed.length} new candidate(s).${r.errors.length ? ` ${r.errors.length} error(s).` : ""}`);
      await load();
    } catch (e) { setNote((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="memory">
      <div className="memory-bar">
        <p>Oni reads only <em>your</em> messages once a day and proposes facts worth remembering. Approved facts go into your Vault with a date and source.</p>
        <button className="primary" disabled={busy} onClick={() => void review()}>{busy ? "Reviewing…" : "Review now"}</button>
      </div>
      {note && <div className="banner">{note}</div>}
      {!facts ? <p className="empty">Loading…</p> : facts.length === 0 ? <p className="empty">Nothing waiting for review.</p> : (
        <ul className="facts">
          {facts.map((f) => (
            <li key={f.id} className="card">
              <p>{f.content}</p>
              <div className="card-actions">
                <button className="primary" onClick={() => void decide(api.approveFact(f.id))}>Approve</button>
                <button onClick={() => void decide(api.declineFact(f.id))}>Decline</button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
