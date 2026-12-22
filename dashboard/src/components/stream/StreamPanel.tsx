// The conversation: Space tabs on top, the one Stream in the middle, the message box below. It lies on the map (see MapStage).
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Loader2, Mic, MicOff, Paperclip, Search, Square, TriangleAlert, X } from "lucide-react";
import { uploadFile, type Attachment } from "@/lib/api";
import { NO_SPACE, streamApi, trustFor, type StreamEvent, type StreamMessage } from "@/lib/stream";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { gatePayload } from "@/lib/api";
import { mapLink } from "@/components/map/link";
import type { VoiceControls } from "@/useVoice";
import { needsQuote, type Filter } from "./model";
import { untrusted } from "./say";
import { AUTO, SpaceChip, SpacesContext, spaceLabel } from "./SpaceChip";
import { SpaceTabs } from "./SpaceTabs";
import { ReplyBlock, TurnSteps, UserLine } from "./Transcript";
import { isSpaceEvent, useSpaces, useStream } from "./useStream";

const fmtDay = (ts: number) => {
  const d = new Date(ts * 1000), now = new Date(), ago = Math.round((new Date(now.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86_400_000);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
};

export function StreamPanel({ voice, onFocus }: { voice?: VoiceControls; onFocus?: (space: string | null) => void }) {
  const { spaces, none, soon, refresh } = useSpaces();
  const [tab, setTab] = useState("all");
  const [q, setQ] = useState<string | null>(null);
  const [since, setSince] = useState<number | null>(null);
  const [searching, setSearching] = useState(false);
  const filter: Filter = useMemo(() => ({ space: tab === "all" ? null : tab, q, since }), [tab, q, since]);
  const onEvent = useCallback((e: StreamEvent) => { if (isSpaceEvent(e)) soon(); }, [soon]);
  const { state, dispatch, loading, error, connected, more } = useStream(filter, onEvent);
  const [careful, setCareful] = useState(false);  // in All, the caution is one line until opened; in its own Space it is said in full
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => { onFocus?.(tab === "all" ? null : tab); mapLink.setSpace(tab === "all" ? null : tab); }, [tab, onFocus]);
  useEffect(() => { mapLink.reset(); setCareful(false); }, [filter]);

  const select = useCallback((t: string) => { setTab(t); setQ(null); setSince(null); setSearching(false); }, []);
  useEffect(() => { mapLink.onPick(select); return () => mapLink.onPick(null); }, [select]);  // a territory on the map was clicked
  const flash = (text: string) => { setNotice(text); setTimeout(() => setNotice((n) => (n === text ? null : n)), 6000); };

  // ---- scrolling: stick to the bottom while there, keep position when older messages load above ------------------
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const lastTop = useRef(0);
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const [showJump, setShowJump] = useState(false);
  const onScroll = () => {
    const el = scroller.current!;
    // Only a hand moving up leaves the end; content or a notice changing the height does not.
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 60) atBottom.current = true;
    else if (el.scrollTop < lastTop.current - 1) atBottom.current = false;
    lastTop.current = el.scrollTop;
    setShowJump(!atBottom.current);
    if (el.scrollTop < 80 && state.hasMore && !loading && since === null) {
      anchor.current = { height: el.scrollHeight, top: el.scrollTop };
      void more();
    }
  };
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (anchor.current) { el.scrollTop = el.scrollHeight - anchor.current.height + anchor.current.top; anchor.current = null; }
    else if (atBottom.current && since === null) el.scrollTop = el.scrollHeight;
  });
  // Steps of finished turns load on their own and make the page taller: stay at the end while we are there.
  const inner = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!inner.current || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => { const el = scroller.current; if (el && atBottom.current && since === null) el.scrollTop = el.scrollHeight; });
    ro.observe(inner.current); if (scroller.current) ro.observe(scroller.current);
    return () => ro.disconnect();
  }, [since]);
  useEffect(() => { atBottom.current = since === null; if (since !== null && scroller.current) scroller.current.scrollTop = 0; }, [key(filter)]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- actions --------------------------------------------------------------------------------------------------
  const refile = async (m: StreamMessage, space: string) => {
    try {
      const r = await streamApi.correct(m.id, space);
      flash(r.queued ? `Moved to ${spaceLabel(space)}` : `Moved to ${spaceLabel(space)}${r.files.length ? ` with ${r.files.length} ${r.files.length === 1 ? "file" : "files"}` : ""}`);
    } catch (e) { flash((e as Error).message); }
  };
  const answer = (id: string, approved: boolean) => { void streamApi.answer(id, approved).catch((e) => flash((e as Error).message)); };

  const userIndex = useMemo(() => {
    const replies = new Map<number, StreamMessage>();
    for (const m of state.messages) if (m.role === "assistant" && m.reply_to !== null) replies.set(m.reply_to, m);
    return replies;
  }, [state.messages]);

  const tainted = (tab === "all" ? [...spaces, ...(none ? [{ id: NO_SPACE, ...none }] : [])] : [...spaces, ...(none ? [{ id: NO_SPACE, ...none }] : [])].filter((s) => s.id === tab))
    .filter((s) => s.tainted.length > 0);
  const orphanApprovals = state.approvals.filter((a) => (filter.space === null || a.space === filter.space)
    && (q || a.message_id === null || !state.messages.some((m) => m.id === a.message_id)));
  const systemLines = state.system.filter((s) => filter.space === null || s.space === filter.space);

  const gate = (a: { id: string; tool: string; input: unknown; reason: string; job?: string | null }, done?: () => void) => (
    <div key={a.id} className="offer-gate">
      {a.job && <p className="turn-note">From a background job, {a.job.replace(/^Automation: /, "")}</p>}
      <InterruptGate payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })} onApprove={() => { answer(a.id, true); done?.(); }} onDecline={() => { answer(a.id, false); done?.(); }} />
    </div>
  );

  return (
    <SpacesContext.Provider value={spaces}>
      <div className="conversation" data-testid="stream-panel">
        <div className="conversation-head">
          <SpaceTabs onRefresh={refresh} spaces={spaces} none={none} active={tab} onSelect={select}
                     onCreate={async (name, description) => { const s = await streamApi.createSpace(name, description); await refresh(); select(s.id); }}
                     onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); if (tab === id) select("all"); }} />
          <button type="button" className="icon-button" onClick={() => setSearching((s) => !s)} aria-label="Search the conversation" aria-expanded={searching} title="Search, or go to a date"><Search aria-hidden /></button>
        </div>
        {searching && <SearchBar q={q} since={since} onSearch={(v) => { setSince(null); setQ(v || null); }} onDate={(d) => { setQ(null); setSince(d); }} onClear={() => { setQ(null); setSince(null); setSearching(false); }} />}
        {tab === "all" && !careful && tainted.length > 0 && (
          <p className="caution" data-testid="taint-line"><TriangleAlert aria-hidden /><span>{tainted.length > 1 ? `Being careful in ${tainted.length} Spaces.` : tainted[0].id === NO_SPACE ? "Being careful where there is no Space." : `Being careful in ${tainted[0].id}.`} <button type="button" onClick={() => setCareful(true)}>See why</button></span></p>
        )}
        {(tab !== "all" || careful) && tainted.map((s) => <TaintNotice key={s.id} space={s.id} reasons={s.tainted} onDone={(t) => { flash(t); void refresh(); }} />)}

        <div ref={scroller} onScroll={onScroll} className="transcript" data-testid="transcript" tabIndex={-1}>
          <div ref={inner} className="transcript-inner">
            {loading && state.messages.length > 0 && since === null && scroller.current && scroller.current.scrollTop < 80 && <p className="turn-note">Fetching earlier messages</p>}
            {!state.hasMore && state.messages.length > 0 && since === null && !q && <p className="turn-note">This is where {tab === "all" ? "the conversation" : spaceLabel(tab)} begins.</p>}
            {q && <p className="turn-note">{state.messages.length} {state.messages.length === 1 ? "message matches" : "messages match"} “{q}”</p>}
            {!loading && state.messages.length === 0 && !error && <Empty tab={tab} searching={!!q || since !== null} />}
            {error && connected && <p className="turn-note is-error" role="alert"><strong>The conversation didn't load.</strong> {error}</p>}

            {state.messages.map((m, i) => {
              const day = fmtDay(m.created_at);
              const prevDay = i > 0 ? fmtDay(state.messages[i - 1].created_at) : null;
              return (
                <Fragment key={m.id}>
                  {day !== prevDay && <h2 className="day">{day}</h2>}
                  {m.role === "user" ? (
                    <>
                      <UserLine message={m} showChip locked={state.live[m.id]?.status === "running"} onChip={(s) => void refile(m, s)} />
                      {!q && (
                        <TurnSteps message={m} live={state.live[m.id]} reply={userIndex.get(m.id)}
                                   approvals={state.approvals.filter((a) => a.message_id === m.id)} onAnswer={answer}
                                   onStop={() => void streamApi.stop(m.space).catch((e) => flash((e as Error).message))} />
                      )}
                      {state.live[m.id]?.status === "queued" && (
                        <p className="turn-status"><button type="button" onClick={() => void streamApi.cancel(m.id).catch((e) => flash((e as Error).message))}>Cancel this message</button></p>
                      )}
                    </>
                  ) : (
                    <ReplyBlock message={m} quote={needsQuote(state.messages, i)} />
                  )}
                </Fragment>
              );
            })}

            {systemLines.map((s) => <p key={s.id} className="turn-note">{tab === "all" && s.space ? `${spaceLabel(s.space)}: ` : ""}{s.text}</p>)}

            {orphanApprovals.map((a) => gate(a))}
            {tab === "all" && state.jobs.filter((j) => !state.approvals.some((a) => a.id === j.id)).map((j) => gate(j, () => dispatch({ type: "dismissJob", id: j.id })))}
            {state.reopens.map((r) => (
              <Offer key={`reopen-${r.messageId}`} testId="reopen-card" yes="Reopen it" no="Leave it"
                     onYes={async () => {
                       await streamApi.setStatus(r.space, "active");
                       await streamApi.correct(r.messageId, r.space).catch(() => undefined);
                       dispatch({ type: "dismissReopen", messageId: r.messageId }); await refresh(); flash(`Reopened ${r.space}`);
                     }}
                     onNo={() => dispatch({ type: "dismissReopen", messageId: r.messageId })}><b>{r.space}</b> is archived. Reopen it and move this message there?</Offer>
            ))}
            {tab === "all" && since === null && !q && !spaces.some((s) => s.running) && !none?.running && (
              <ArchiveOffers spaces={spaces} onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); }} />
            )}
            {state.suggestions.map((s) => (
              <Offer key={s.messageId} testId="suggest-card" yes="Create it" no="No"
                     onYes={async () => {
                       const made = await streamApi.createSpace(s.name, s.description);
                       await streamApi.correct(s.messageId, made.id).catch(() => undefined);
                       dispatch({ type: "dismissSuggestion", messageId: s.messageId }); await refresh(); flash(`Created ${made.id}`);
                     }}
                     onNo={async () => { await streamApi.declineSpace(s.name).catch(() => undefined); dispatch({ type: "dismissSuggestion", messageId: s.messageId }); }}>
                This looks like something new. Make a Space called <b>{s.name}</b>{s.description ? ` (${s.description})` : ""}?</Offer>
            ))}
            {since !== null && state.hasMore && <p className="turn-status"><button type="button" disabled={loading} onClick={() => void more()}>Show later messages</button></p>}
          </div>
        </div>

        <div className="conversation-foot">
          {showJump && since === null && (
            <button type="button" className="jump" onClick={() => { const el = scroller.current!; el.scrollTop = el.scrollHeight; }}><ArrowDown aria-hidden />Latest</button>
          )}
          {notice && <p className="flash" role="status">{notice}</p>}
          <Composer tab={tab} isRunning={(id) => (id === NO_SPACE ? !!none?.running : !!spaces.find((s) => s.id === id)?.running)}
                    voice={voice} onSent={(r) => { if (r.position > 0) flash(`Number ${r.position} in line in ${spaceLabel(r.space)}`); if (since !== null || q) { setSince(null); setQ(null); } atBottom.current = true; }}
                    onError={flash} />
        </div>
      </div>
    </SpacesContext.Provider>
  );
}

const key = (f: Filter) => `${f.space}|${f.q}|${f.since}`;

function Empty({ tab, searching }: { tab: string; searching: boolean }) {
  if (searching) return <p className="turn-note">Nothing found.</p>;
  if (tab !== "all") return <p className="turn-note">Nothing in {spaceLabel(tab)} yet.</p>;
  return (
    <div className="empty">
      <h2>Ask for anything on this Mac.</h2>
      <p>Your notes, calendar, messages, files and apps. Oni files each message in the right Space by itself; the Space above a message shows where it went, and you can move it.</p>
    </div>
  );
}

function SearchBar({ q, since, onSearch, onDate, onClear }: {
  q: string | null; since: number | null; onSearch: (q: string) => void; onDate: (ts: number) => void; onClear: () => void;
}) {
  const [text, setText] = useState(q ?? "");
  const date = since !== null ? new Date(since * 1000 - new Date(since * 1000).getTimezoneOffset() * 60000).toISOString().slice(0, 10) : "";
  return (
    <form className="search" role="search" onSubmit={(e) => { e.preventDefault(); onSearch(text.trim()); }}>
      <input autoFocus type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Search this conversation" aria-label="Search text" />
      <label>Go to<input type="date" value={date} aria-label="Go to date" onChange={(e) => { if (e.target.value) { const [y, m, d] = e.target.value.split("-").map(Number); onDate(new Date(y, m - 1, d).getTime() / 1000); } }} /></label>
      <button type="button" className="icon-button" onClick={onClear} aria-label="Close search"><X aria-hidden /></button>
    </form>
  );
}

function TaintNotice({ space, reasons, onDone }: { space: string; reasons: string[]; onDone: (text: string) => void }) {
  const [busy, setBusy] = useState(false);
  const trusts = reasons.map(trustFor).filter((t): t is NonNullable<ReturnType<typeof trustFor>> => t !== null);
  const unique = [...new Map(trusts.map((t) => [`${t.kind}:${t.value}`, t])).values()];
  const untaint = async () => {
    setBusy(true);
    try { const r = await streamApi.untaint(space); onDone(`${spaceLabel(space)} is back to normal${r.released ? `, and ${r.released} waiting ${r.released === 1 ? "action went" : "actions went"} ahead` : ""}`); }
    catch (e) { onDone((e as Error).message); } finally { setBusy(false); }
  };
  const read = [...new Set(reasons.map(untrusted))].join(" and ");
  return (
    <div className="caution" data-testid="taint-bar">
      <TriangleAlert aria-hidden />
      <p title={reasons.join("\n")}><strong>{space === NO_SPACE ? "Careful in messages with no Space." : `Careful in ${space}.`}</strong> Oni read {read}, so it asks before it changes or deletes anything.</p>
      <div>
        <button type="button" disabled={busy} title="Untaint: let Oni work normally in this Space again" onClick={() => void untaint()}>It's fine this time</button>
        {unique.map((t) => (
          <button key={`${t.kind}:${t.value}`} type="button" disabled={busy}
                  onClick={async () => { setBusy(true); try { await streamApi.trust(t.kind, t.value); } catch (e) { onDone((e as Error).message); setBusy(false); return; } setBusy(false); await untaint(); }}>
            Always trust {t.value}
          </button>
        ))}
      </div>
    </div>
  );
}

const KEPT = "oni-archive-kept";
const STALE_DAYS = 30;
function keptAt(): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(KEPT) ?? "{}") ?? {}; } catch { return {}; }
}

/** Active Spaces unused for STALE_DAYS, unless kept within the last STALE_DAYS (plan decision 16: Oni suggests, you click). */
export function staleSpaces(spaces: { id: string; status: string; last_at: number | null }[], kept: Record<string, number>, now = Date.now() / 1000) {
  const limit = STALE_DAYS * 86400;
  return spaces.filter((s) => s.status === "active" && s.last_at !== null && now - s.last_at > limit && !(kept[s.id] && now - kept[s.id] < limit))
    .map((s) => ({ id: s.id, days: Math.floor((now - (s.last_at ?? now)) / 86400) }));
}

function ArchiveOffers({ spaces, onArchive }: { spaces: { id: string; status: string; last_at: number | null }[]; onArchive: (id: string) => Promise<void> }) {
  const [kept, setKept] = useState(keptAt);
  const keep = (id: string) => {
    const next = { ...kept, [id]: Date.now() / 1000 };
    setKept(next);
    try { localStorage.setItem(KEPT, JSON.stringify(next)); } catch { /* not persisted */ }
  };
  return (
    <>
      {staleSpaces(spaces, kept).map((s) => (
        <Offer key={s.id} testId="archive-card" yes="Archive it" no="Keep it" onYes={() => onArchive(s.id)} onNo={() => keep(s.id)}>You haven't used <b>{s.id}</b> in {s.days} days. Archive it? Its notes and files stay.</Offer>
      ))}
    </>
  );
}

/** Something Oni suggests: one quiet sentence and two words to answer it with. */
function Offer({ children, yes, no, testId, onYes, onNo }: { children: React.ReactNode; yes: string; no: string; testId: string; onYes: () => Promise<void>; onNo: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="offer" data-testid={testId}>
      <p>{children}</p>
      <span>
        <button type="button" disabled={busy} onClick={() => { setBusy(true); void onYes().finally(() => setBusy(false)); }}>{yes}</button>
        <button type="button" disabled={busy} onClick={onNo}>{no}</button>
      </span>
    </div>
  );
}

function Composer({ tab, isRunning, voice, onSent, onError }: {
  tab: string; isRunning: (space: string) => boolean; voice?: VoiceControls;
  onSent: (r: { space: string; route: string; position: number }) => void; onError: (text: string) => void;
}) {
  const [text, setText] = useState("");
  const [chip, setChip] = useState<string>(AUTO);
  const [files, setFiles] = useState<Attachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  useEffect(() => { setChip(tab === "all" ? AUTO : tab); }, [tab]);
  useEffect(() => { const el = input.current; if (el) { el.style.height = "auto"; el.style.height = `${Math.min(el.scrollHeight, 180)}px`; } }, [text]);

  const target = chip === AUTO ? null : chip;
  const send = async () => {
    const body = text.trim();
    if (!body || sending || uploading) return;
    setSending(true);
    try {
      const r = await streamApi.send(body, target, files.map((f) => f.path));
      setText(""); setFiles([]);
      if (tab === "all") setChip(AUTO);
      onSent(r);
    } catch (e) { onError((e as Error).message); } finally { 
      setSending(false);
      // On a phone the keyboard goes away and the map comes back, to show where Oni is going.
      if (window.innerWidth < 820) input.current?.blur(); else input.current?.focus();
    }
  };
  const attach = async (list: FileList | null) => {
    if (!list?.length) return;
    setUploading(true);
    try { const up = await Promise.all([...list].slice(0, 5).map(uploadFile)); setFiles((f) => [...f, ...up].slice(0, 5)); }
    catch (e) { onError((e as Error).message); } finally { setUploading(false); if (picker.current) picker.current.value = ""; }
  };
  const stopSpace = target ?? (tab === "all" ? null : tab);
  const live = voice?.phase === "live";

  const running = !!stopSpace && isRunning(stopSpace);

  return (
    <div className="composer" data-testid="composer" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void attach(e.dataTransfer.files); }}>
      {files.length > 0 && (
        <ul className="composer-files" aria-label="Attached files">
          {files.map((f) => <li key={f.path}>{f.filename}<button type="button" aria-label={`Remove ${f.filename}`} onClick={() => setFiles((x) => x.filter((y) => y.path !== f.path))}><X aria-hidden /></button></li>)}
        </ul>
      )}
      <textarea ref={input} rows={1} value={text} onChange={(e) => setText(e.target.value)} aria-label="Message Oni"
                placeholder={live ? "Talking. You can type too" : tab === "all" ? "Message Oni" : `Message Oni in ${spaceLabel(tab)}`}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }} />
      <div className="composer-row">
        <SpaceChip value={target} auto={chip === AUTO} allowAuto onChange={setChip} title="Where this message is filed" />
        <span className="composer-actions">
          <input ref={picker} type="file" multiple hidden onChange={(e) => void attach(e.target.files)} />
          <button type="button" className="icon-button" onClick={() => picker.current?.click()} aria-label="Attach files" title="Attach files">{uploading ? <Loader2 className="animate-spin" aria-hidden /> : <Paperclip aria-hidden />}</button>
          {voice && (
            <button type="button" className="icon-button" data-live={live || undefined} onClick={() => (live ? voice.stop() : voice.start())} aria-pressed={live} aria-label={live ? "End Talk" : "Talk"}
                    title={live ? "End the call" : "Talk to Oni"} disabled={voice.phase === "connecting"}>
              {voice.phase === "connecting" ? <Loader2 className="animate-spin" aria-hidden /> : live ? <MicOff aria-hidden /> : <Mic aria-hidden />}
            </button>
          )}
          {running && <button type="button" className="icon-button" onClick={() => void streamApi.stop(stopSpace!).catch((e) => onError((e as Error).message))} aria-label="Stop" title={`Stop what Oni is doing in ${spaceLabel(stopSpace)}`}><Square aria-hidden /></button>}
          <button type="button" className="send" onClick={() => void send()} disabled={!text.trim() || sending || uploading} aria-label="Send" title="Send">{sending ? <Loader2 className="animate-spin" aria-hidden /> : <ArrowUp aria-hidden />}</button>
        </span>
      </div>
    </div>
  );
}
