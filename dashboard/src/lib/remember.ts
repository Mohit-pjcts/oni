import { useCallback, useState } from "react";

/** One value kept in this browser. Storage can be missing or full: the page then works, and forgets. */
export function remember(key: string, value: unknown): void {
  try { if (value === null || value === "") localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value)); } catch { /* not kept */ }
}
export function recall<T>(key: string, fallback: T): T {
  try { const raw = localStorage.getItem(key); return raw === null ? fallback : (JSON.parse(raw) as T); } catch { return fallback; }
}

export function useRemembered<T>(key: string, fallback: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => recall(key, fallback));
  const set = useCallback((v: T) => { setValue(v); remember(key, v); }, [key]);
  return [value, set];
}
