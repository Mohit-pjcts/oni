import { useEffect, useRef } from "react";
import { PLACES, type Tab } from "./places";

export interface Shortcut { keys: string[]; what: string; always?: boolean }
const MOD = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";

/** What the shortcuts window lists. `always` ones work while you type; the rest are single keys and can be switched off. */
export const SHORTCUTS: { group: string; items: Shortcut[] }[] = [
  { group: "Anywhere", items: [
    { keys: [MOD, "K"], what: "Find a place, a Space or a command", always: true },
    { keys: [MOD, "+"], what: "Larger text", always: true }, { keys: [MOD, "−"], what: "Smaller text", always: true }, { keys: [MOD, "0"], what: "Normal text size", always: true },
    { keys: ["?"], what: "Show this list" },
  ] },
  { group: "Go to", items: PLACES.map((p, i) => ({ keys: [String(i + 1)], what: p.label })) },
  { group: "In Chat", items: [
    { keys: ["/"], what: "Write a message" }, { keys: ["F"], what: "Search the conversation" }, { keys: ["S"], what: "Open a Space" },
    { keys: ["R"], what: "Reading mode, on and off" }, { keys: ["M"], what: "Open the map, and close it" },
    { keys: ["Enter"], what: "Send", always: true }, { keys: ["Shift", "Enter"], what: "New line", always: true },
  ] },
];

export interface ShortcutActions { palette: () => void; help: () => void; go: (t: Tab) => void; compose: () => void; search: () => void; spaces: () => void; reading: () => void; map: () => void }

const typing = (t: EventTarget | null) => t instanceof HTMLElement && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName));

/** The action a key press asks for, if any. Single keys never fire while you type, in a dialog, or when they are switched off. */
export function actionFor(e: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "target">, single: boolean, busy: boolean): ((a: ShortcutActions) => void) | null {
  if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") return (a) => a.palette();
  if (!single || busy || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return null;
  if (/^[1-8]$/.test(e.key)) return (a) => a.go(PLACES[Number(e.key) - 1].value);
  const table: Record<string, (a: ShortcutActions) => void> = { "?": (a) => a.help(), "/": (a) => a.compose(), f: (a) => a.search(), s: (a) => a.spaces(), r: (a) => a.reading(), m: (a) => a.map() };
  return table[e.key.toLowerCase()] ?? null;
}

export function useShortcuts(actions: ShortcutActions, single: boolean): void {
  const now = useRef(actions);
  now.current = actions;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      const act = actionFor(e, single, !!document.querySelector("dialog[open], [role=menu]"));
      if (act) { e.preventDefault(); act(now.current); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [single]);
}
