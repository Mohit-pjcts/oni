// Wires the conversation's reducer to the API: the first page, scroll-back, the live event feed, and the Spaces list.
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { streamApi, streamEvents, type SpaceInfo, type SpaceState, type StreamEvent, type StreamMessage } from "@/lib/stream";
import { recall, remember } from "@/lib/remember";
import { initialState, preview, reduce, type Filter, type LiveStep, type Outgoing } from "./model";

export const PAGE = 40;
const OUTBOX = "oni-outbox";
const SPACE_EVENTS = new Set(["message", "running", "reply", "refiled", "cancelled", "untainted", "rollover", "turn.taint", "turn.error"]);
export const isSpaceEvent = (e: StreamEvent) => SPACE_EVENTS.has(e.type);

/** The last list anyone read, so the command palette knows the Spaces from its first letter. */
let known: SpaceInfo[] = [];
export const knownSpaces = () => known;

export function useSpaces() {
  const [spaces, setSpaces] = useState<SpaceInfo[]>(knownSpaces);
  const [none, setNone] = useState<SpaceState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const refresh = useCallback(async () => {
    try { const r = await streamApi.spaces(); setSpaces(r.spaces); known = r.spaces; setNone(r.none); setError(null); }
    catch (e) { setError((e as Error).message); }
  }, []);
  /** Many events arrive together (a reply, then a rollover): refresh once they settle. */
  const soon = useCallback(() => { clearTimeout(timer.current); timer.current = setTimeout(() => void refresh(), 250); }, [refresh]);
  useEffect(() => { void refresh(); const id = setInterval(() => void refresh(), 60_000); return () => { clearInterval(id); clearTimeout(timer.current); }; }, [refresh]);
  return { spaces, none, error, refresh, soon };
}

/** Words arrive faster than the screen can show them: hand them on once per frame, in order, with whatever came between. */
function perFrame(apply: (events: StreamEvent[]) => void) {
  let waiting: StreamEvent[] = [], id: ReturnType<typeof setTimeout> | null = null;
  const flush = () => { if (id) clearTimeout(id); id = null; const now = waiting; waiting = []; if (now.length) apply(now); };
  return {
    push(e: StreamEvent) {
      const last = waiting[waiting.length - 1];
      if (e.type === "turn.delta" && last?.type === "turn.delta" && last.message_id === e.message_id && !last.data.agent && !e.data.agent) waiting[waiting.length - 1] = { ...last, data: { ...last.data, text: last.data.text + e.data.text } };
      else waiting.push(e);
      if (e.type !== "turn.delta") flush(); else id ??= setTimeout(flush, 33);
    },
    flush,
  };
}

const keyOf = (f: Filter) => `${f.space}|${f.q}|${f.since}`;

/** `traced` turns a turn's stored record into steps, so a reload in the middle of a turn shows what it already did. */
export function useStream(filter: Filter, onEvent: ((e: StreamEvent) => void) | undefined, traced: (turnId: string) => Promise<LiveStep[] | null>) {
  const [state, dispatch] = useReducer(reduce, filter, (f) => ({ ...initialState(f), outbox: recall<Outgoing[]>(OUTBOX, []).map((o) => ({ ...o, error: o.error ?? "The page was closed before Oni confirmed it." })) }));
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const current = useRef(filter), handler = useRef(onEvent), trace = useRef(traced);
  handler.current = onEvent; trace.current = traced;
  const pending = useRef<StreamEvent[] | null>(null), snapshot = useRef(0);
  const seen = useRef(new Map<string, StreamMessage[]>()), shown = useRef({ key: keyOf(filter), messages: state.messages });
  if (shown.current.key === keyOf(state.filter)) shown.current.messages = state.messages;

  useEffect(() => { remember(OUTBOX, state.outbox.length ? state.outbox : null); }, [state.outbox]);

  const refresh = useCallback(async () => {
    const version = ++snapshot.current, wanted = current.current;
    pending.current = [];
    setLoading(true);
    try {
      const page = await streamApi.page({ ...wanted, limit: PAGE });
      if (version !== snapshot.current) return;
      dispatch({ type: "page", page, older: false, limit: PAGE });
      setError(null);
      for (const run of Object.values(page.running)) if (run.turn_id) void trace.current(run.turn_id).then((steps) => { if (steps?.length) dispatch({ type: "catchUp", messageId: run.message_id, steps }); });
    } catch (e) {
      if (version === snapshot.current) setError((e as Error).message);
    } finally {
      if (version === snapshot.current) {
        for (const event of pending.current ?? []) dispatch({ type: "event", event });
        pending.current = null;
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    current.current = filter;
    const old = shown.current;
    seen.current.set(old.key, old.messages);
    if (old.key !== keyOf(filter)) {
      const all = seen.current.get("null|null|null") ?? [];
      const messages = seen.current.get(keyOf(filter)) ?? preview(all, filter);
      shown.current = { key: keyOf(filter), messages };
      dispatch({ type: "filter", filter, messages });
    }
    void refresh();
  }, [filter, refresh]);

  // One connection for as long as the page lives. Whatever the filter, every event is about the one conversation.
  useEffect(() => {
    const ctl = new AbortController();
    const feed = perFrame((events) => {
      for (const event of events) { if (pending.current) pending.current.push(event); else dispatch({ type: "event", event }); }
    });
    void (async () => {
      let wait = 500;
      while (!ctl.signal.aborted) {
        try {
          for await (const event of streamEvents(ctl.signal)) {
            if (ctl.signal.aborted) return;
            if (event.type === "hello") { setConnected(true); wait = 500; void refresh(); }  // a snapshot after subscribing closes the gap
            else { feed.push(event); handler.current?.(event); }
          }
        } catch { /* reconnect below */ }
        if (ctl.signal.aborted) return;
        feed.flush();
        setConnected(false);
        await new Promise((r) => setTimeout(r, wait));
        wait = Math.min(wait * 2, 5000);
      }
    })();
    return () => ctl.abort();
  }, [refresh]);

  const more = useCallback(async () => {
    if (loading || !state.hasMore || !state.messages.length) return;
    setLoading(true);
    const cursor = filter.since === null ? { before: state.messages[0].id } : { after: state.messages[state.messages.length - 1].id };
    try {
      const page = await streamApi.page({ ...filter, ...cursor, limit: PAGE });
      if (current.current === filter) dispatch({ type: "page", page, older: true, limit: PAGE });
    } catch (e) {
      if (current.current === filter) setError((e as Error).message);
    } finally {
      if (current.current === filter) setLoading(false);
    }
  }, [loading, state.hasMore, state.messages, filter]);

  /** Shows the message at once and sends it. True when Oni has it. */
  const send = useCallback(async (item: Outgoing): Promise<{ space: string; position: number } | null> => {
    dispatch({ type: "sending", item: { ...item, error: null } });
    try {
      const r = await streamApi.send(item.text, item.space, item.files);
      dispatch({ type: "sent", key: item.key, messageId: r.message_id, space: r.space, now: Date.now() / 1000 });
      return r;
    } catch (e) {
      dispatch({ type: "unsent", key: item.key, error: (e as Error).message });
      return null;
    }
  }, []);

  return { state, dispatch, loading, error, connected, more, send };
}
