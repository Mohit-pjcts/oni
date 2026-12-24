// The conversation: Space tabs on top, the one Stream in the middle, the message box below. It stands beside the city (see CityStage).
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, Search, TriangleAlert, X } from "lucide-react";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { cityLink } from "@/city/link";
import { IconButton } from "@/components/ui/Button";
import { Failed, Loading } from "@/components/ui/State";
import { chatBus } from "@/lib/chatBus";
import { recall, remember } from "@/lib/remember";
import { NO_SPACE, streamApi, type StreamEvent, type StreamMessage } from "@/lib/stream";
import type { VoiceControls } from "@/useVoice";
import { Composer } from "./Composer";
import { needsQuote, type Filter, type Outgoing } from "./model";
import { ArchiveOffers, Offer, TaintNotice } from "./Offers";
import { question } from "./say";
import { SpacesContext, spaceLabel } from "./SpaceChip";
import { SpaceTabs } from "./SpaceTabs";
import { ReplyBlock, SendingLine, traceSteps, TurnSteps, UserLine } from "./Transcript";
import { isSpaceEvent, useSpaces, useStream } from "./useStream";

const fmtDay = (ts: number) => {
  const d = new Date(ts * 1000), now = new Date(), ago = Math.round((new Date(now.toDateString()).getTime() - new Date(d.toDateString()).getTime()) / 86_400_000);
  if (ago === 0) return "Today";
  if (ago === 1) return "Yesterday";
  return d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
};

/** What a screen reader hears while you write or wait elsewhere on the page. */
function announce(e: StreamEvent): string | null {
  const where = e.space && e.space !== NO_SPACE ? ` in ${e.space}` : "";
  if (e.type === "reply") { const text = String(e.data.content ?? "").replace(/[*_`#>]/g, "").trim(); return `Oni answered${where}. ${text.length > 240 ? `${text.slice(0, 240)}…` : text}`; }
  if (e.type === "turn.approval_request" || e.type === "job_approval") return `Oni is asking${where}. ${question(String(e.data.tool ?? ""), e.data.input).title}`;
  if (e.type === "turn.error" && e.data.kind !== "cancelled") return `Oni couldn't finish${where}.`;
  return null;
}

/** The Space a message without one goes to: Oni stays where you last wrote for ten minutes (router.py), then usually files it nowhere. */
export function likelySpace(messages: StreamMessage[], now = Date.now() / 1000): string {
  const last = [...messages].reverse().find((m) => m.role === "user");
  return last && now - last.created_at < 600 ? last.space : NO_SPACE;
}

/** Where you were reading when the page was closed: the message at the top of the view, and how far into it. */
interface ReadingPlace { space: string; id: number; offset: number }
const PLACE = "oni-reading-place", SPACE = "oni-space";

export function StreamPanel({ voice, offline = false, onFocus }: { voice?: VoiceControls; offline?: boolean; onFocus?: (space: string | null) => void }) {
  const { spaces, none, soon, refresh } = useSpaces();
  const [tab, setTab] = useState<string>(() => recall(SPACE, "all"));
  const [q, setQ] = useState<string | null>(null);
  const [since, setSince] = useState<number | null>(null);
  const [searching, setSearching] = useState(false);
  const filter: Filter = useMemo(() => ({ space: tab === "all" ? null : tab, q, since }), [tab, q, since]);
  const [said, setSaid] = useState("");  // for a screen reader: that something happened, not every word of it
  const movesRef = useRef(new Map<number, string>());  // messages to file elsewhere as soon as Oni has answered them
  const answeredRef = useRef(new Set<number>());
  const refileRef = useRef<(id: number, space: string) => Promise<void>>(async () => undefined);
  const onEvent = useCallback((e: StreamEvent) => {
    if (isSpaceEvent(e)) soon();
    const news = announce(e);
    if (news) setSaid(news);
    if (e.type !== "reply" || e.message_id === null) return;
    answeredRef.current.add(e.message_id);
    const to = movesRef.current.get(e.message_id);
    if (to && movesRef.current.delete(e.message_id)) void refileRef.current(e.message_id, to);
  }, [soon]);
  const { state, dispatch, loading, error, connected, more, send } = useStream(filter, onEvent, traceSteps);
  const [careful, setCareful] = useState(false);  // in All, the caution is one line until opened; in its own Space it is said in full
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => { onFocus?.(tab === "all" ? null : tab); cityLink.setSpace(tab === "all" ? null : tab); }, [tab, onFocus]);
  useEffect(() => { cityLink.reset(); setCareful(false); }, [filter]);

  const select = useCallback((t: string) => { setTab(t); remember(SPACE, t === "all" ? null : t); setQ(null); setSince(null); setSearching(false); }, []);
  useEffect(() => chatBus.on((c) => { if (c.do === "search") setSearching(true); else if (c.do === "space") select(c.id); }), [select]);
  useEffect(() => { cityLink.onPick(select); return () => cityLink.onPick(null); }, [select]);  // the name of a district was clicked
  const flash = (text: string) => { setNotice(text); setTimeout(() => setNotice((n) => (n === text ? null : n)), 6000); };

  // ---- scrolling: stick to the bottom while there, keep position when older messages load above ------------------
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const lastTop = useRef(0);
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const [showJump, setShowJump] = useState(false);
  const saving = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const savePlace = () => {
    const el = scroller.current;
    if (!el?.clientHeight) return;
    const top = el.getBoundingClientRect().top, first = atBottom.current ? undefined : [...el.querySelectorAll<HTMLElement>("[data-message-id]")].reverse().find((m) => m.getBoundingClientRect().top <= top + 40);
    remember(PLACE, first ? { space: tab, id: Number(first.dataset.messageId), offset: first.getBoundingClientRect().top - top } satisfies ReadingPlace : null);
  };
  const place = useRef<ReadingPlace | null>(recall<ReadingPlace | null>(PLACE, null));
  const onScroll = () => {
    const el = scroller.current!;
    // Only a hand moving up leaves the end; content or a notice changing the height does not.
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 60) atBottom.current = true;
    else if (el.scrollTop < lastTop.current - 1) atBottom.current = false;
    lastTop.current = el.scrollTop;
    setShowJump(!atBottom.current);
    clearTimeout(saving.current);
    saving.current = setTimeout(savePlace, 200);
    if (el.scrollTop < 80 && state.hasMore && !loading && since === null) {
      anchor.current = { height: el.scrollHeight, top: el.scrollTop };
      void more();
    }
  };
  // Runs after every change of the page, because any of them can move its end. It sets state once at most, right after a reload.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (place.current && state.messages.length) {  // back to where you were reading before the reload
      const { space, id, offset } = place.current, line = space === tab ? el.querySelector(`[data-message-id="${id}"]`) : null;
      place.current = null;
      if (line) { atBottom.current = false; el.scrollTop += line.getBoundingClientRect().top - el.getBoundingClientRect().top - offset; lastTop.current = el.scrollTop; setShowJump(true); }
    }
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
  const first = useRef(true);
  useEffect(() => { if (first.current) { first.current = false; return; } atBottom.current = since === null; setShowJump(false); if (since !== null && scroller.current) scroller.current.scrollTop = 0; }, [key(filter)]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- actions --------------------------------------------------------------------------------------------------
  const refile = async (id: number, space: string) => {
    try {
      const r = await streamApi.correct(id, space);
      flash(r.queued ? `Moved to ${spaceLabel(space)}` : `Moved to ${spaceLabel(space)}${r.files.length ? ` with ${r.files.length} ${r.files.length === 1 ? "file" : "files"}` : ""}`);
    } catch (e) { flash((e as Error).message); }
  };
  useEffect(() => { refileRef.current = refile; });
  /** After an offer was accepted. Its message is usually still being answered, and Oni moves no message while it works on it. */
  const fileUnder = async (id: number, space: string, did: string) => {
    if (state.live[id]?.status === "running" && !answeredRef.current.has(id)) { movesRef.current.set(id, space); flash(`${did}. Your message moves there once it is answered.`); }
    else { flash(did); await refile(id, space); }
  };
  const answer = (id: string, approved: boolean) => { void streamApi.answer(id, approved).catch((e) => flash((e as Error).message)); };

  const deliver = (item: Outgoing) => {
    if (since !== null || q) { setSince(null); setQ(null); setSearching(false); }
    atBottom.current = true;
    void send(item).then((r) => { if (r && r.position > 0) flash(`Number ${r.position} in line in ${spaceLabel(r.space)}`); });
  };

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
      <InterruptGate tool={a.tool} input={a.input} reason={a.reason} onApprove={() => { answer(a.id, true); done?.(); }} onDecline={() => { answer(a.id, false); done?.(); }} />
    </div>
  );

  return (
    <SpacesContext.Provider value={spaces}>
      <div className="conversation" data-testid="stream-panel">
        <h1 className="sr-only">{tab === "all" ? "Conversation" : `Conversation in ${spaceLabel(tab)}`}</h1>
        <p className="sr-only" aria-live="polite" data-testid="announcer">{said}</p>
        <div className="conversation-head">
          <SpaceTabs onRefresh={refresh} spaces={spaces} none={none} active={tab} onSelect={select}
                     onCreate={async (name, description) => { const s = await streamApi.createSpace(name, description); await refresh(); select(s.id); }}
                     onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); if (tab === id) select("all"); }} />
          <IconButton label="Search, or go to a date" keys="F" onClick={() => setSearching((s) => !s)} aria-expanded={searching}><Search aria-hidden /></IconButton>
        </div>
        {searching && <SearchBar q={q} since={since} onSearch={(v) => { setSince(null); setQ(v || null); }} onDate={(d) => { setQ(null); setSince(d); }} onClear={() => { setQ(null); setSince(null); setSearching(false); }} />}
        {tab === "all" && !careful && tainted.length > 0 && (
          <p className="caution" data-testid="taint-line"><TriangleAlert aria-hidden /><span>{tainted.length > 1 ? `Standing email permissions suspended in ${tainted.length} Spaces.` : tainted[0].id === NO_SPACE ? "Standing email permissions suspended where there is no Space." : `Standing email permissions suspended in ${tainted[0].id}.`} <button type="button" className="link" onClick={() => setCareful(true)}>See why</button></span></p>
        )}
        {(tab !== "all" || careful) && tainted.map((s) => <TaintNotice key={s.id} space={s.id} reasons={s.tainted} onDone={(t) => { flash(t); void refresh(); }} />)}

        {/* A scroll area takes the focus, so the arrow keys can move it. */}
        {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
        <div ref={scroller} onScroll={onScroll} className="transcript" id="transcript" data-testid="transcript" tabIndex={0} role="region" aria-label={tab === "all" ? "Conversation" : `Conversation in ${spaceLabel(tab)}`}>
          <div ref={inner} className="transcript-inner" aria-busy={loading && !state.messages.length}>
            {loading && state.messages.length > 0 && since === null && scroller.current && scroller.current.scrollTop < 80 && <p className="turn-note">Fetching earlier messages</p>}
            {!state.hasMore && state.messages.length > 0 && since === null && !q && <p className="turn-note">This is where {tab === "all" ? "the conversation" : spaceLabel(tab)} begins.</p>}
            {q && <p className="turn-note">{state.messages.length} {state.messages.length === 1 ? "message matches" : "messages match"} “{q}”</p>}
            {loading && !state.messages.length && !error && <div className="first-load"><Loading what="the conversation" rows={4} height="4.5rem" /></div>}
            {!loading && state.messages.length === 0 && !state.outbox.length && !error && !offline && <Empty tab={tab} searching={!!q || since !== null} />}
            {error && (connected || !state.messages.length) && <Failed what="The conversation" error={error} />}

            {state.messages.map((m, i) => {
              const day = fmtDay(m.created_at);
              const prevDay = i > 0 ? fmtDay(state.messages[i - 1].created_at) : null;
              return (
                <Fragment key={m.id}>
                  {day !== prevDay && <h2 className="day">{day}</h2>}
                  {m.role === "user" ? (
                    <>
                      <UserLine message={m} showChip locked={state.live[m.id]?.status === "running"} onChip={(s) => void refile(m.id, s)} />
                      {!q && (
                        <TurnSteps message={m} live={state.live[m.id]} reply={userIndex.get(m.id)}
                                   approvals={state.approvals.filter((a) => a.message_id === m.id)} onAnswer={answer}
                                   onStop={() => void streamApi.stop(m.space).catch((e) => flash((e as Error).message))} />
                      )}
                      {state.live[m.id]?.status === "queued" && (
                        <p className="turn-status"><button type="button" className="link" onClick={() => void streamApi.cancel(m.id).catch((e) => flash((e as Error).message))}>Cancel this message</button></p>
                      )}
                    </>
                  ) : (
                    <ReplyBlock message={m} quote={needsQuote(state.messages, i)} />
                  )}
                </Fragment>
              );
            })}

            {state.outbox.filter((o) => !q && since === null && (filter.space === null || (o.space ?? filter.space) === filter.space)).map((o) => (
              <SendingLine key={o.key} item={o} onRetry={() => deliver(o)} onEdit={() => { dispatch({ type: "dropped", key: o.key }); chatBus.send({ do: "compose", text: o.text }); }} onDrop={() => dispatch({ type: "dropped", key: o.key })} />
            ))}
            {systemLines.map((s) => <p key={s.id} className="turn-note">{tab === "all" && s.space ? `${spaceLabel(s.space)}: ` : ""}{s.text}</p>)}

            {orphanApprovals.map((a) => gate(a))}
            {tab === "all" && state.jobs.filter((j) => !state.approvals.some((a) => a.id === j.id)).map((j) => gate(j, () => dispatch({ type: "dismissJob", id: j.id })))}
            {state.reopens.map((r) => (
              <Offer key={`reopen-${r.messageId}`} testId="reopen-card" yes="Reopen it" no="Leave it"
                     onYes={async () => {
                       await streamApi.setStatus(r.space, "active");
                       dispatch({ type: "dismissReopen", messageId: r.messageId }); await refresh(); await fileUnder(r.messageId, r.space, `Reopened ${r.space}`);
                     }}
                     onNo={() => dispatch({ type: "dismissReopen", messageId: r.messageId })}><b>{r.space}</b> is archived. Reopen it and move this message there?</Offer>
            ))}
            {tab === "all" && since === null && !q && state.messages.length > 0 && !spaces.some((s) => s.running) && !none?.running && (
              <ArchiveOffers spaces={spaces} onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); }} />
            )}
            {state.suggestions.map((s) => (
              <Offer key={s.messageId} testId="suggest-card" yes="Create it" no="No"
                     onYes={async () => {
                       const made = await streamApi.createSpace(s.name, s.description);
                       dispatch({ type: "dismissSuggestion", messageId: s.messageId }); await refresh(); await fileUnder(s.messageId, made.id, `Created ${made.id}`);
                     }}
                     onNo={async () => { await streamApi.declineSpace(s.name).catch(() => undefined); dispatch({ type: "dismissSuggestion", messageId: s.messageId }); }}>
                This looks like something new. Make a Space called <b>{s.name}</b>{s.description ? ` (${s.description})` : ""}?</Offer>
            ))}
            {since !== null && state.hasMore && <p className="turn-status"><button type="button" className="link" disabled={loading} onClick={() => void more()}>Show later messages</button></p>}
          </div>
        </div>

        <div className="conversation-foot">
          {showJump && since === null && (
            <button type="button" className="jump" onClick={() => { const el = scroller.current!; atBottom.current = true; el.scrollTop = el.scrollHeight; setShowJump(false); }}><ArrowDown aria-hidden />Latest</button>
          )}
          {notice && <p className="flash" role="status">{notice}</p>}
          <Composer tab={tab} likely={likelySpace(state.messages)} isRunning={(id) => (id === NO_SPACE ? !!none?.running : !!spaces.find((s) => s.id === id)?.running)} voice={voice} onSend={deliver} onError={flash} />
        </div>
      </div>
    </SpacesContext.Provider>
  );
}

const key = (f: Filter) => `${f.space}|${f.q}|${f.since}`;

function Empty({ tab, searching }: { tab: string; searching: boolean }) {
  if (searching) return <p className="turn-note">Nothing found.</p>;
  if (tab !== "all") return <p className="turn-note">Nothing in {spaceLabel(tab)} yet.</p>;
  const tries = ["What is on today?", "Find my notes about ", "Remind me tomorrow to "];
  return (
    <div className="empty">
      <h2>Ask for anything on this Mac.</h2>
      <p>Your notes, calendar, messages, files and apps. Oni files each message in the right Space by itself. The Space above a message shows where it went, and you can move it.</p>
      <ul aria-label="Things to try">{tries.map((t) => <li key={t}><button type="button" className="link" onClick={() => chatBus.send({ do: "compose", text: t })}>{t.trim()}{t.endsWith(" ") && "…"}</button></li>)}</ul>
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
      <input ref={(el) => el?.focus()} type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="Search this conversation" aria-label="Search text" onKeyDown={(e) => { if (e.key === "Escape") onClear(); }} />
      <label>Go to<input type="date" value={date} aria-label="Go to date" onChange={(e) => { if (e.target.value) { const [y, m, d] = e.target.value.split("-").map(Number); onDate(new Date(y, m - 1, d).getTime() / 1000); } }} /></label>
      <IconButton label="Close search" onClick={onClear}><X aria-hidden /></IconButton>
    </form>
  );
}
