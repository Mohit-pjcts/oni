// What Oni says around the conversation: that it is being careful, and small suggestions you answer with one word.
import { useState, type ReactNode } from "react";
import { TriangleAlert } from "lucide-react";
import { plainError } from "@/components/ui/State";
import { recall, remember } from "@/lib/remember";
import { NO_SPACE, streamApi, trustFor } from "@/lib/stream";
import { untrusted } from "./say";
import { spaceLabel } from "./SpaceChip";

export function TaintNotice({ space, reasons, onDone }: { space: string; reasons: string[]; onDone: (text: string) => void }) {
  const [busy, setBusy] = useState(false);
  const trusts = reasons.map(trustFor).filter((t): t is NonNullable<ReturnType<typeof trustFor>> => t !== null);
  const unique = [...new Map(trusts.map((t) => [`${t.kind}:${t.value}`, t])).values()];
  const untaint = async () => {
    setBusy(true);
    try { const r = await streamApi.untaint(space); onDone(`${spaceLabel(space)} can use standing email permissions again${r.released ? `, and ${r.released} waiting ${r.released === 1 ? "email went" : "emails went"} ahead` : ""}`); }
    catch (e) { onDone((e as Error).message); } finally { setBusy(false); }
  };
  const trust = async (kind: "site" | "sender", value: string) => {
    setBusy(true);
    try { await streamApi.trust(kind, value); } catch (e) { onDone((e as Error).message); setBusy(false); return; }
    await untaint();
  };
  const read = [...new Set(reasons.map(untrusted))].join(" and ");
  return (
    <div className="caution" data-testid="taint-bar">
      <TriangleAlert aria-hidden />
      <p title={reasons.join("\n")}><strong>{space === NO_SPACE ? "Untrusted reads outside a Space." : `Untrusted reads in ${space}.`}</strong> Oni read {read}, so standing email permissions are suspended.</p>
      <div>
        <button type="button" className="link" disabled={busy} title="Restore standing email permissions for this Space" onClick={() => void untaint()}>Restore email permissions</button>
        {unique.map((t) => <button key={`${t.kind}:${t.value}`} type="button" className="link" disabled={busy} onClick={() => void trust(t.kind, t.value)}>Always trust {t.value}</button>)}
      </div>
    </div>
  );
}

/** Something Oni suggests: one quiet sentence and two words to answer it with. */
export function Offer({ children, yes, no, testId, onYes, onNo }: { children: ReactNode; yes: string; no: string; testId: string; onYes: () => Promise<void>; onNo: () => void }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const accept = async () => {
    setBusy(true); setError(null);
    try { await onYes(); } catch (e) { setError(plainError((e as Error).message)); } finally { setBusy(false); }
  };
  return (
    <div className="offer" data-testid={testId}>
      <p>{children}{error && <span role="alert" className="text-alarm"> That didn't work. {error}</span>}</p>
      <span>
        <button type="button" className="link" disabled={busy} onClick={() => void accept()}>{yes}</button>
        <button type="button" className="link" disabled={busy} onClick={onNo}>{no}</button>
      </span>
    </div>
  );
}

const KEPT = "oni-archive-kept", STALE_DAYS = 30;

/** Active Spaces unused for STALE_DAYS, unless kept within the last STALE_DAYS (plan decision 16: Oni suggests, you click). */
export function staleSpaces(spaces: { id: string; status: string; last_at: number | null }[], kept: Record<string, number>, now = Date.now() / 1000) {
  const limit = STALE_DAYS * 86400;
  return spaces.filter((s) => s.status === "active" && s.last_at !== null && now - s.last_at > limit && !(kept[s.id] && now - kept[s.id] < limit))
    .map((s) => ({ id: s.id, days: Math.floor((now - (s.last_at ?? now)) / 86400) }));
}

export function ArchiveOffers({ spaces, onArchive }: { spaces: { id: string; status: string; last_at: number | null }[]; onArchive: (id: string) => Promise<void> }) {
  const [kept, setKept] = useState<Record<string, number>>(() => recall(KEPT, {}) ?? {});
  const keep = (id: string) => { const next = { ...kept, [id]: Date.now() / 1000 }; setKept(next); remember(KEPT, next); };
  return <>
    {staleSpaces(spaces, kept).map((s) => (
      <Offer key={s.id} testId="archive-card" yes="Archive it" no="Keep it" onYes={() => onArchive(s.id)} onNo={() => keep(s.id)}>You haven't used <b>{s.id}</b> in {s.days} days. Archive it? Its notes and files stay.</Offer>
    ))}
  </>;
}
