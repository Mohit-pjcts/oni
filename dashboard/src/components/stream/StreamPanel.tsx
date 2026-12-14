// Panel C: the one Stream, Claude Code style. Space tabs on top, the transcript in the middle, the input box below.
import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, CalendarSearch, Loader2, Mic, MicOff, Paperclip, Search, Send, ShieldAlert, Sparkles, Square, X } from "lucide-react";
import { uploadFile, type Attachment } from "@/lib/api";
import { NO_SPACE, streamApi, trustFor, type StreamEvent, type StreamMessage } from "@/lib/stream";
import { InterruptGate } from "@/components/chat/InterruptGate";
import { gatePayload } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { VoiceControls } from "@/useVoice";
import { needsQuote, type Filter } from "./model";
import { AUTO, SpaceChip, SpacesContext, spaceLabel } from "./SpaceChip";
import { SpaceTabs } from "./SpaceTabs";
import { ReplyBlock, TurnSteps, UserLine } from "./Transcript";
import { isSpaceEvent, useSpaces, useStream } from "./useStream";

const fmtDay = (ts: number) => new Date(ts * 1000).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" });

export function StreamPanel({ voice, onFocus }: { voice?: VoiceControls; onFocus?: (space: string | null) => void }) {
  const { spaces, none, soon, refresh } = useSpaces();
  const [tab, setTab] = useState("all");
  const [q, setQ] = useState<string | null>(null);
  const [since, setSince] = useState<number | null>(null);
  const [searching, setSearching] = useState(false);
  const filter: Filter = useMemo(() => ({ space: tab === "all" ? null : tab, q, since }), [tab, q, since]);
  const onEvent = useCallback((e: StreamEvent) => { if (isSpaceEvent(e)) soon(); }, [soon]);
  const { state, dispatch, loading, error, connected, more } = useStream(filter, onEvent);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => { onFocus?.(tab === "all" ? null : tab); }, [tab, onFocus]);

  const select = (t: string) => { setTab(t); setQ(null); setSince(null); setSearching(false); };
  const flash = (text: string) => { setNotice(text); setTimeout(() => setNotice((n) => (n === text ? null : n)), 6000); };

  // ---- scrolling: stick to the bottom while there, keep position when older messages load above ------------------
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const [showJump, setShowJump] = useState(false);
  const onScroll = () => {
    const el = scroller.current!;
    atBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60;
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
  useEffect(() => { atBottom.current = since === null; if (since !== null && scroller.current) scroller.current.scrollTop = 0; }, [key(filter)]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- actions --------------------------------------------------------------------------------------------------
  const refile = async (m: StreamMessage, space: string) => {
    try {
      const r = await streamApi.correct(m.id, space);
      flash(r.queued ? `moved to ${spaceLabel(space)}` : `re-filed to ${spaceLabel(space)}${r.files.length ? `, moved ${r.files.length} file(s)` : ""}`);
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
  const suggestions = state.suggestions;
  const orphanApprovals = state.approvals.filter((a) => (filter.space === null || a.space === filter.space)
    && (q || a.message_id === null || !state.messages.some((m) => m.id === a.message_id)));
  const systemLines = state.system.filter((s) => filter.space === null || s.space === filter.space);

  return (
    <SpacesContext.Provider value={spaces}>
      <div className="flex h-full min-h-0 flex-col" data-testid="stream-panel">
        <div className="flex items-end">
          <div className="min-w-0 flex-1">
            <SpaceTabs onRefresh={refresh} spaces={spaces} none={none} active={tab} onSelect={select}
                       onCreate={async (name, description) => { const s = await streamApi.createSpace(name, description); await refresh(); select(s.id); }}
                       onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); if (tab === id) select("all"); }} />
          </div>
          <div className="flex shrink-0 items-center gap-1 border-b border-graphite/30 pl-2 pr-8 pb-1">
            <span title={connected ? "live" : "reconnecting"} className={cn("inline-block size-1.5 rounded-full", connected ? "bg-emerald-400" : "bg-amber-400 animate-pulse")} />
            <button type="button" onClick={() => setSearching((s) => !s)} aria-label="Search the Stream" title="Search and jump to a date" className={cn("rounded p-1 text-muted-foreground hover:text-foreground", searching && "text-accent-signal")}>
              <Search className="size-3.5" />
            </button>
          </div>
        </div>

        {searching && <SearchBar q={q} since={since} onSearch={(v) => { setSince(null); setQ(v || null); }} onDate={(d) => { setQ(null); setSince(d); }} onClear={() => { setQ(null); setSince(null); setSearching(false); }} />}

        {tainted.map((s) => <TaintBar key={s.id} space={s.id} reasons={s.tainted} onDone={(t) => { flash(t); void refresh(); }} />)}

        <div ref={scroller} onScroll={onScroll} className="relative min-h-0 flex-1 overflow-y-auto px-4 pb-4" data-testid="transcript">
          {loading && state.messages.length > 0 && since === null && <div className="flex justify-center py-2"><Loader2 className="size-3.5 animate-spin text-muted-foreground" /></div>}
          {!state.hasMore && state.messages.length > 0 && since === null && !q && <div className="py-3 text-center font-mono text-[0.66rem] text-muted-foreground">beginning of {tab === "all" ? "the Stream" : spaceLabel(tab)}</div>}
          {since !== null && <div className="sticky top-0 z-10 -mx-4 bg-card/80 px-4 py-1 font-mono text-[0.68rem] text-accent-signal backdrop-blur">from {fmtDay(since)}</div>}
          {q && <div className="py-2 font-mono text-[0.68rem] text-muted-foreground">{state.messages.length} message(s) matching “{q}”</div>}
          {!loading && state.messages.length === 0 && !error && <Empty tab={tab} searching={!!q || since !== null} />}
          {error && <div className="my-2 rounded-md border border-rust/40 bg-rust/10 px-3 py-2 text-xs text-rust">{error}</div>}

          {state.messages.map((m, i) => {
            const day = fmtDay(m.created_at);
            const prevDay = i > 0 ? fmtDay(state.messages[i - 1].created_at) : null;
            return (
              <Fragment key={m.id}>
                {day !== prevDay && <div className="mt-4 flex items-center gap-2 font-mono text-[0.62rem] uppercase tracking-wider text-muted-foreground"><span className="h-px flex-1 bg-graphite/30" />{day}<span className="h-px flex-1 bg-graphite/30" /></div>}
                {m.role === "user" ? (
                  <>
                    <UserLine message={m} showChip locked={state.live[m.id]?.status === "running"} onChip={(s) => void refile(m, s)} />
                    {!q && (
                      <TurnSteps message={m} live={state.live[m.id]} reply={userIndex.get(m.id)}
                                 approvals={state.approvals.filter((a) => a.message_id === m.id)} onAnswer={answer}
                                 onStop={() => void streamApi.stop(m.space).catch((e) => flash((e as Error).message))} />
                    )}
                    {state.live[m.id]?.status === "queued" && (
                      <button type="button" onClick={() => void streamApi.cancel(m.id).catch((e) => flash((e as Error).message))} className="ml-3 font-mono text-[0.68rem] text-muted-foreground hover:text-rust">cancel</button>
                    )}
                  </>
                ) : (
                  <ReplyBlock message={m} quote={needsQuote(state.messages, i)} />
                )}
              </Fragment>
            );
          })}

          {systemLines.map((s) => <div key={s.id} className="mt-2 font-mono text-[0.66rem] text-muted-foreground">· {tab === "all" && s.space ? `${spaceLabel(s.space)}: ` : ""}{s.text}</div>)}

          {orphanApprovals.map((a) => (
            <div key={a.id} className="my-2 max-w-xl">{a.job && <div className="mb-1 font-mono text-[0.68rem] text-muted-foreground">background job: {a.job}</div>}<InterruptGate payload={gatePayload({ tool: a.tool, input: a.input, reason: a.reason })} onApprove={() => answer(a.id, true)} onDecline={() => answer(a.id, false)} /></div>
          ))}
          {tab === "all" && state.jobs.filter((j) => !state.approvals.some((a) => a.id === j.id)).map((j) => (
            <div key={j.id} className="my-2 max-w-xl">
              <div className="mb-1 font-mono text-[0.68rem] text-muted-foreground">background job: {j.job}</div>
              <InterruptGate payload={gatePayload({ tool: j.tool, input: j.input, reason: j.reason })}
                             onApprove={() => { answer(j.id, true); dispatch({ type: "dismissJob", id: j.id }); }}
                             onDecline={() => { answer(j.id, false); dispatch({ type: "dismissJob", id: j.id }); }} />
            </div>
          ))}
          {state.reopens.map((r) => (
            <OfferCard key={`reopen-${r.messageId}`} testId="reopen-card" yes="Reopen"
                       body={<><b>{r.space}</b> is archived. Reopen it and move this message there?</>}
                       onYes={async () => {
                         await streamApi.setStatus(r.space, "active");
                         await streamApi.correct(r.messageId, r.space).catch(() => undefined);
                         dispatch({ type: "dismissReopen", messageId: r.messageId }); await refresh(); flash(`reopened ${r.space}`);
                       }}
                       onNo={() => dispatch({ type: "dismissReopen", messageId: r.messageId })} />
          ))}
          {tab === "all" && since === null && !q && (
            <ArchiveOffers spaces={spaces} onArchive={async (id) => { await streamApi.setStatus(id, "archived").catch((e) => flash((e as Error).message)); await refresh(); }} />
          )}
          {suggestions.map((s) => (
            <SuggestCard key={s.messageId} name={s.name} description={s.description}
                         onCreate={async () => {
                           const made = await streamApi.createSpace(s.name, s.description);
                           await streamApi.correct(s.messageId, made.id).catch(() => undefined);
                           dispatch({ type: "dismissSuggestion", messageId: s.messageId }); await refresh(); flash(`created ${made.id}`);
                         }}
                         onNo={async () => { await streamApi.declineSpace(s.name).catch(() => undefined); dispatch({ type: "dismissSuggestion", messageId: s.messageId }); }} />
          ))}
          {since !== null && state.hasMore && (
            <button type="button" className="my-3 w-full rounded border border-graphite/30 py-1 font-mono text-[0.7rem] text-muted-foreground hover:text-foreground"
                    disabled={loading} onClick={() => void more()}>load later</button>
          )}
        </div>

        {showJump && since === null && (
          <button type="button" onClick={() => { const el = scroller.current!; el.scrollTop = el.scrollHeight; }} aria-label="Jump to the latest"
                  className="absolute bottom-24 right-6 z-20 rounded-full border border-graphite/40 bg-card/90 p-1.5 shadow"><ArrowDown className="size-3.5" /></button>
        )}
        {notice && <div className="mx-4 mb-1 truncate font-mono text-[0.68rem] text-accent-signal" role="status">{notice}</div>}
        <Composer tab={tab} isRunning={(id) => (id === NO_SPACE ? !!none?.running : !!spaces.find((s) => s.id === id)?.running)}
                  voice={voice} onSent={(r) => { if (tab === "all") flash(`→ ${spaceLabel(r.space)} (${r.route}${r.position > 0 ? `, queued #${r.position}` : ""})`); if (since !== null || q) { setSince(null); setQ(null); } atBottom.current = true; }}
                  onError={flash} />
      </div>
    </SpacesContext.Provider>
  );
}

const key = (f: Filter) => `${f.space}|${f.q}|${f.since}`;

function Empty({ tab, searching }: { tab: string; searching: boolean }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-1 py-10 text-center text-sm text-muted-foreground">
      {searching ? "Nothing found." : tab === "all" ? <>Talk to Oni. It files each message into a Space on its own.<span className="text-xs">The chip by the input shows where it went; click it to move it.</span></> : `Nothing in ${spaceLabel(tab)} yet.`}
    </div>
  );
}

function SearchBar({ q, since, onSearch, onDate, onClear }: {
  q: string | null; since: number | null; onSearch: (q: string) => void; onDate: (ts: number) => void; onClear: () => void;
}) {
  const [text, setText] = useState(q ?? "");
  const date = since !== null ? new Date(since * 1000 - new Date(since * 1000).getTimezoneOffset() * 60000).toISOString().slice(0, 10) : "";
  return (
    <form className="flex items-center gap-2 border-b border-graphite/30 px-3 py-1.5" onSubmit={(e) => { e.preventDefault(); onSearch(text.trim()); }}>
      <Search className="size-3.5 text-muted-foreground" />
      <input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Search this view…" aria-label="Search text"
             className="min-w-0 flex-1 bg-transparent text-xs outline-none placeholder:text-muted-foreground" />
      <label className="flex items-center gap-1 text-muted-foreground" title="Jump to a date">
        <CalendarSearch className="size-3.5" />
        <input type="date" value={date} aria-label="Jump to date" onChange={(e) => { if (e.target.value) { const [y, m, d] = e.target.value.split("-").map(Number); onDate(new Date(y, m - 1, d).getTime() / 1000); } }}
               className="bg-transparent font-mono text-[0.68rem] outline-none [color-scheme:dark]" />
      </label>
      <button type="button" onClick={onClear} aria-label="Close search" className="rounded p-0.5 text-muted-foreground hover:text-foreground"><X className="size-3.5" /></button>
    </form>
  );
}

function TaintBar({ space, reasons, onDone }: { space: string; reasons: string[]; onDone: (text: string) => void }) {
  const [busy, setBusy] = useState(false);
  const trusts = reasons.map(trustFor).filter((t): t is NonNullable<ReturnType<typeof trustFor>> => t !== null);
  const unique = [...new Map(trusts.map((t) => [`${t.kind}:${t.value}`, t])).values()];
  const untaint = async () => {
    setBusy(true);
    try { const r = await streamApi.untaint(space); onDone(`${spaceLabel(space)} untainted${r.released ? `, released ${r.released}` : ""}`); }
    catch (e) { onDone((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-amber-400/30 bg-amber-400/5 px-3 py-1 font-mono text-[0.68rem] text-amber-300" data-testid="taint-bar">
      <ShieldAlert className="size-3.5" />
      <span className="min-w-0 flex-1 truncate" title={reasons.join("\n")}>{spaceLabel(space)} is tainted: {reasons[reasons.length - 1]}</span>
      <button type="button" disabled={busy} onClick={() => void untaint()} className="rounded border border-amber-400/50 px-1.5 hover:bg-amber-400/10">Untaint</button>
      {unique.map((t) => (
        <button key={`${t.kind}:${t.value}`} type="button" disabled={busy} className="rounded border border-amber-400/50 px-1.5 hover:bg-amber-400/10"
                onClick={async () => { setBusy(true); try { await streamApi.trust(t.kind, t.value); } catch (e) { onDone((e as Error).message); setBusy(false); return; } setBusy(false); await untaint(); }}>
          Always trust {t.value}
        </button>
      ))}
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
        <OfferCard key={s.id} testId="archive-card" yes="Archive" no="Keep"
                   body={<><b>{s.id}</b> hasn't been used in {s.days} days. Archive it? Its notes and files stay, and it stays searchable.</>}
                   onYes={() => onArchive(s.id)} onNo={() => keep(s.id)} />
      ))}
    </>
  );
}

function OfferCard({ body, yes, no = "No", testId, onYes, onNo }: {
  body: React.ReactNode; yes: string; no?: string; testId: string; onYes: () => Promise<void>; onNo: () => void;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="my-2 flex max-w-xl items-start gap-2 rounded-lg border border-graphite/40 bg-card/50 px-3 py-2 text-xs" data-testid={testId}>
      <div className="min-w-0 flex-1">{body}</div>
      <button type="button" disabled={busy} onClick={() => { setBusy(true); void onYes().finally(() => setBusy(false)); }} className="rounded bg-accent-signal px-2 py-0.5 text-white">{yes}</button>
      <button type="button" disabled={busy} onClick={onNo} className="rounded px-2 py-0.5 text-muted-foreground hover:text-foreground">{no}</button>
    </div>
  );
}

function SuggestCard({ name, description, onCreate, onNo }: { name: string; description: string; onCreate: () => Promise<void>; onNo: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <div className="my-2 flex max-w-xl items-start gap-2 rounded-lg border border-accent-signal/40 bg-accent-signal/5 px-3 py-2 text-xs" data-testid="suggest-card">
      <Sparkles className="mt-0.5 size-3.5 text-accent-signal" />
      <div className="min-w-0 flex-1">
        <div>Make a Space <b>{name}</b>?</div>
        {description && <div className="text-muted-foreground">{description}</div>}
      </div>
      <button type="button" disabled={busy} onClick={() => { setBusy(true); void onCreate().finally(() => setBusy(false)); }} className="rounded bg-accent-signal px-2 py-0.5 text-white">Create</button>
      <button type="button" disabled={busy} onClick={onNo} className="rounded px-2 py-0.5 text-muted-foreground hover:text-foreground">No</button>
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
    } catch (e) { onError((e as Error).message); } finally { setSending(false); input.current?.focus(); }
  };
  const attach = async (list: FileList | null) => {
    if (!list?.length) return;
    setUploading(true);
    try { const up = await Promise.all([...list].slice(0, 5).map(uploadFile)); setFiles((f) => [...f, ...up].slice(0, 5)); }
    catch (e) { onError((e as Error).message); } finally { setUploading(false); if (picker.current) picker.current.value = ""; }
  };
  const stopSpace = target ?? (tab === "all" ? null : tab);
  const live = voice?.phase === "live";

  return (
    <div className="border-t border-graphite/30 px-3 pb-3 pt-2" data-testid="composer"
         onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); void attach(e.dataTransfer.files); }}>
      {files.length > 0 && (
        <div className="mb-1.5 flex flex-wrap gap-1">
          {files.map((f) => (
            <span key={f.path} className="inline-flex items-center gap-1 rounded bg-graphite/20 px-1.5 py-0.5 font-mono text-[0.66rem]">
              {f.filename}<button type="button" aria-label={`Remove ${f.filename}`} onClick={() => setFiles((x) => x.filter((y) => y.path !== f.path))}><X className="size-2.5" /></button>
            </span>
          ))}
        </div>
      )}
      <div className="flex items-end gap-2 rounded-lg border border-graphite/40 bg-background/40 px-2 py-1.5 focus-within:border-accent-signal/60">
        <span className="select-none pb-1 font-mono text-sm text-accent-signal" aria-hidden>&gt;</span>
        <textarea ref={input} rows={1} value={text} onChange={(e) => setText(e.target.value)} aria-label="Message Oni"
                  placeholder={live ? "Talking… (type too, if you like)" : tab === "all" ? "Message Oni" : `Message Oni in ${spaceLabel(tab)}`}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }}
                  className="max-h-[180px] min-w-0 flex-1 resize-none bg-transparent py-0.5 text-[0.86rem] outline-none placeholder:text-muted-foreground" />
        <div className="flex shrink-0 items-center gap-1 pb-0.5">
          <SpaceChip value={target} auto={chip === AUTO} allowAuto onChange={setChip} title="Where this message goes (auto lets Oni decide)" />
          <input ref={picker} type="file" multiple hidden onChange={(e) => void attach(e.target.files)} />
          <button type="button" onClick={() => picker.current?.click()} aria-label="Attach files" title="Attach files" className="rounded p-1 text-muted-foreground hover:text-foreground">
            {uploading ? <Loader2 className="size-3.5 animate-spin" /> : <Paperclip className="size-3.5" />}
          </button>
          {voice && (
            <button type="button" onClick={() => (live ? voice.stop() : voice.start())} aria-pressed={live} aria-label={live ? "End Talk" : "Talk"}
                    title={live ? "End the voice call" : "Talk to Oni (realtime voice)"} disabled={voice.phase === "connecting"}
                    className={cn("rounded p-1", live ? "text-accent-signal" : "text-muted-foreground hover:text-foreground", live && voice.speaking && "animate-pulse")}>
              {voice.phase === "connecting" ? <Loader2 className="size-3.5 animate-spin" /> : live ? <MicOff className="size-3.5" /> : <Mic className="size-3.5" />}
            </button>
          )}
          {stopSpace && isRunning(stopSpace) && (
            <button type="button" onClick={() => void streamApi.stop(stopSpace).catch((e) => onError((e as Error).message))} aria-label="Stop" title={`Stop the running turn in ${spaceLabel(stopSpace)}`}
                    className="rounded p-1 text-rust hover:bg-rust/10"><Square className="size-3.5" /></button>
          )}
          <button type="button" onClick={() => void send()} disabled={!text.trim() || sending || uploading} aria-label="Send" className="rounded bg-accent-signal p-1 text-white disabled:opacity-40">
            {sending ? <Loader2 className="size-3.5 animate-spin" /> : <Send className="size-3.5" />}
          </button>
        </div>
      </div>
    </div>
  );
}
