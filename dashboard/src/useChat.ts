import { useCallback, useEffect, useRef, useState } from "react";
import type { OniApi } from "./api";
import { addUser, applyEvent, emptyView, fromHistory, type View } from "./timeline";

/** One thread's live view: loads history, streams turns, reattaches to a turn already running server-side. */
export function useChat(api: OniApi, threadId: string | null, running: boolean) {
  const [view, setView] = useState<View>(emptyView());
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const consume = useCallback(async (stream: AsyncGenerator<import("./api").OniEvent>) => {
    try {
      for await (const e of stream) setView((v) => applyEvent(v, e));
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    abort.current?.abort();
    setError(null);
    setReady(false);
    if (!threadId) {
      setView(emptyView());
      return;
    }
    const ctl = new AbortController();
    abort.current = ctl;
    let cancelled = false;
    api.messages(threadId).then(async (m) => {
      if (cancelled) return;
      setView(fromHistory(m));
      setReady(true);
      if (running) await consume(api.attach(threadId, 0, ctl.signal));
    }).catch((e) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
      ctl.abort();
    };
    // `running` is deliberately read once per thread switch; later changes come from the stream itself
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, threadId, consume]);

  const send = useCallback(async (prompt: string) => {
    if (!threadId || !prompt.trim()) return;
    setError(null);
    setView((v) => addUser(v, prompt));
    const ctl = new AbortController();
    abort.current = ctl;
    await consume(api.turn(threadId, prompt, ctl.signal));
  }, [api, threadId, consume]);

  const stop = useCallback(async () => {
    if (threadId) await api.stop(threadId).catch(() => undefined);
  }, [api, threadId]);

  const answer = useCallback((id: string, approved: boolean) => api.answer(id, approved).catch((e) => setError(e.message)), [api]);

  return { view, error, ready, send, stop, answer };
}
