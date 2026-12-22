// How a tab gets its data. Tabs stay mounted once opened, so what you typed and where you scrolled survive leaving; they fetch
// again when you come back, when a turn finishes (it may have changed the board or the calendar), and when Oni answers again.
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

export const PanelContext = createContext<{ visible: boolean; tick: number }>({ visible: true, tick: 0 });

export interface PanelData<T> { data: T | null; error: string | null; loading: boolean; at: Date | null; reload: () => Promise<void>; set: (fn: (old: T) => T) => void }

export function usePanelData<T>(load: () => Promise<T>, opts: { every?: number; hold?: boolean } = {}): PanelData<T> {
  const { visible, tick } = useContext(PanelContext);
  const [data, setData] = useState<T | null>(null), [error, setError] = useState<string | null>(null), [loading, setLoading] = useState(true), [at, setAt] = useState<Date | null>(null);
  const turn = useRef(0), loader = useRef(load), hold = useRef(opts.hold);
  loader.current = load; hold.current = opts.hold;
  const reload = useCallback(async () => {
    const mine = ++turn.current;
    setLoading(true);
    try { const next = await loader.current(); if (mine === turn.current) { setData(next); setError(null); setAt(new Date()); } }
    catch (e) { if (mine === turn.current) setError((e as Error).message); }
    finally { if (mine === turn.current) setLoading(false); }
  }, []);
  useEffect(() => { if (visible) void reload(); }, [visible, tick, reload]);
  // Poll only while someone is looking, and look again soon after a failure so a page recovers by itself.
  const every = error ? 5000 : opts.every;
  useEffect(() => {
    if (!visible || !every) return;
    const id = setInterval(() => { if (!document.hidden && !hold.current) void reload(); }, every);
    return () => clearInterval(id);
  }, [visible, every, reload]);
  const set = useCallback((fn: (old: T) => T) => { turn.current++; setLoading(false); setData((d) => (d === null ? d : fn(d))); }, []);
  return { data, error, loading, at, reload, set };
}
