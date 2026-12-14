// Wires panel C's reducer to the API: the first page, scroll-back, the live event feed, and the Spaces list.
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { streamApi, streamEvents, type SpaceInfo, type SpaceState, type StreamEvent } from "@/lib/stream";
import { initialState, reduce, type Filter } from "./model";

export const PAGE = 40;
const SPACE_EVENTS = new Set(["message", "running", "reply", "refiled", "cancelled", "untainted", "rollover", "turn.taint", "turn.error"]);

export function useSpaces() {
  const [spaces, setSpaces] = useState<SpaceInfo[]>([]);
  const [none, setNone] = useState<SpaceState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const refresh = useCallback(async () => {
    try { const r = await streamApi.spaces(); setSpaces(r.spaces); setNone(r.none); setError(null); }
    catch (e) { setError((e as Error).message); }
  }, []);
  /** Many events arrive together (a reply, then a rollover): refresh once they settle. */
  const soon = useCallback(() => { clearTimeout(timer.current); timer.current = setTimeout(() => void refresh(), 250); }, [refresh]);
  useEffect(() => { void refresh(); const id = setInterval(() => void refresh(), 60_000); return () => { clearInterval(id); clearTimeout(timer.current); }; }, [refresh]);
  return { spaces, none, error, refresh, soon };
}

export function useStream(filter: Filter, onEvent?: (e: StreamEvent) => void) {
  const [state, dispatch] = useReducer(reduce, filter, initialState);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const current = useRef(filter);
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    current.current = filter;
    const ctl = new AbortController();
    dispatch({ type: "filter", filter });
    setLoading(true);
    setConnected(false);
    let snapshot = 0;
    const pending: { events: StreamEvent[] | null } = { events: null };

    const refresh = async () => {
      const version = ++snapshot;
      pending.events = [];
      try {
        const page = await streamApi.page({ ...filter, limit: PAGE });
        if (ctl.signal.aborted || version !== snapshot) return;
        dispatch({ type: "page", page, older: false, limit: PAGE });
        setError(null);
      } catch (e) {
        if (!ctl.signal.aborted && version === snapshot) setError((e as Error).message);
      } finally {
        if (!ctl.signal.aborted && version === snapshot) {
          for (const event of pending.events ?? []) dispatch({ type: "event", event });
          pending.events = null;
          setLoading(false);
        }
      }
    };
    void refresh();
    (async () => {
      let wait = 500;
      while (!ctl.signal.aborted) {
        try {
          for await (const event of streamEvents(ctl.signal)) {
            if (ctl.signal.aborted) return;
            if (event.type === "hello") {
              setConnected(true);
              wait = 500;
              void refresh(); // snapshot after subscribing closes the gap on first connect and reconnect
            } else {
              if (pending.events) pending.events.push(event);
              else dispatch({ type: "event", event });
              handler.current?.(event);
            }
          }
        } catch { /* reconnect below */ }
        if (ctl.signal.aborted) return;
        setConnected(false);
        await new Promise((r) => setTimeout(r, wait));
        wait = Math.min(wait * 2, 10_000);
      }
    })();
    return () => ctl.abort();
  }, [filter]);

  const more = useCallback(async () => {
    if (loading || !state.hasMore || !state.messages.length) return;
    setLoading(true);
    const cursor = filter.since === null
      ? { before: state.messages[0].id }
      : { after: state.messages[state.messages.length - 1].id };
    try {
      const page = await streamApi.page({ ...filter, ...cursor, limit: PAGE });
      if (current.current === filter) dispatch({ type: "page", page, older: true, limit: PAGE });
    } catch (e) {
      if (current.current === filter) setError((e as Error).message);
    } finally {
      if (current.current === filter) setLoading(false);
    }
  }, [loading, state.hasMore, state.messages, filter]);

  return { state, dispatch, loading, error, connected, more };
}

export const isSpaceEvent = (e: StreamEvent) => SPACE_EVENTS.has(e.type);
