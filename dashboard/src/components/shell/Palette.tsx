// Cmd K: type a few letters of a place, a Space or something to do. What matches nothing can be written to Oni instead.
import { useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, FolderOpen, Keyboard, Map as MapIcon, PenLine, Plus, Search, Send, Square, type LucideIcon } from "lucide-react";
import { Illustration } from "@/components/ui/Illustration";
import { Dialog } from "@/components/ui/Dialog";
import { chatBus } from "@/lib/chatBus";
import { PLACES, type Tab } from "@/lib/places";
import { streamApi, type SpaceInfo } from "@/lib/stream";
import { knownSpaces } from "@/components/stream/useStream";
import { useTheme, type Theme } from "@/lib/theme";
import { THEMES } from "./ThemeButton";

export interface Command { id: string; label: string; group: string; icon: LucideIcon; words?: string; run: () => void }

/** Best matches first: the start of the name, then the start of any word, then letters in order. */
export function rank(commands: Command[], text: string): Command[] {
  const q = text.trim().toLowerCase();
  if (!q) return commands;
  const score = (c: Command) => {
    const name = c.label.toLowerCase(), all = `${name} ${c.words ?? ""}`.toLowerCase();
    if (name.startsWith(q)) return 0;
    if (all.split(/\s+/).some((w) => w.startsWith(q))) return 1;
    if (all.includes(q)) return 2;
    let at = 0;
    for (const ch of q) { at = name.indexOf(ch, at) + 1; if (!at) return Infinity; }
    return q.length > 2 ? 3 : Infinity;
  };
  return commands.map((c, i) => ({ c, i, s: score(c) })).filter((x) => x.s < Infinity).sort((a, b) => a.s - b.s || a.i - b.i).map((x) => x.c);
}

export function Palette({ onClose, go, onReading, onMap, onHelp, reading }: { onClose: () => void; go: (t: Tab) => void; onReading: () => void; onMap: () => void; onHelp: () => void; reading: boolean }) {
  const [text, setText] = useState(""), [at, setAt] = useState(0), [spaces, setSpaces] = useState<SpaceInfo[]>(knownSpaces);
  const { setTheme } = useTheme();
  const list = useRef<HTMLUListElement>(null);
  useEffect(() => { void streamApi.spaces().then((r) => setSpaces(r.spaces)).catch(() => undefined); }, []);

  const commands = useMemo<Command[]>(() => {
    const chat = (fn: () => void) => () => { go("chat"); setTimeout(fn, 0); };  // after the dialog has given focus back
    return [
      ...PLACES.map((p) => ({ id: p.value, label: p.label, group: "Go to", icon: p.icon, run: () => go(p.value) })),
      { id: "compose", label: "Write a message", group: "Chat", icon: PenLine, words: "new ask", run: chat(() => chatBus.send({ do: "compose" })) },
      { id: "search", label: "Search the conversation", group: "Chat", icon: Search, words: "find date history", run: chat(() => chatBus.send({ do: "search" })) },
      { id: "read", label: reading ? "Leave reading mode" : "Reading mode", group: "Chat", icon: BookOpen, words: "focus hide map", run: chat(onReading) },
      { id: "map", label: "Open the map", group: "Chat", icon: MapIcon, words: "vault notes graph", run: chat(onMap) },
      ...spaces.filter((s) => s.running).map((s) => ({ id: `stop-${s.id}`, label: `Stop ${s.id}`, group: "Chat", icon: Square, words: "cancel", run: () => void streamApi.stop(s.id).catch(() => undefined) })),
      ...spaces.filter((s) => s.status === "active").map((s) => ({ id: `space-${s.id}`, label: s.id, group: "Spaces", icon: FolderOpen, words: s.aliases.join(" "), run: chat(() => chatBus.send({ do: "space", id: s.id })) })),
      { id: "new-space", label: "New Space or manage Spaces", group: "Spaces", icon: Plus, words: "create archive reopen learned", run: chat(() => chatBus.send({ do: "spaces" })) },
      ...(Object.keys(THEMES) as Theme[]).map((t) => ({ id: `theme-${t}`, label: `Theme: ${THEMES[t].label}`, group: "Settings", icon: THEMES[t].icon, words: "colour appearance", run: () => setTheme(t) })),
      { id: "keys", label: "Keyboard shortcuts", group: "Settings", icon: Keyboard, words: "help", run: () => setTimeout(onHelp, 0) },
    ];
  }, [spaces, go, onReading, onMap, onHelp, reading, setTheme]);

  const found = rank(commands, text), typed = text.trim();
  const rows: Command[] = typed.length > 2 ? [...found, { id: "write", label: `Write to Oni: ${typed}`, group: "Ask", icon: Send, run: () => { go("chat"); setTimeout(() => chatBus.send({ do: "compose", text: typed }), 0); } }] : found;
  const pick = Math.min(at, rows.length - 1);
  const run = (c: Command | undefined) => { if (c) { onClose(); c.run(); } };
  useEffect(() => { list.current?.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "nearest" }); }, [pick, text]);

  return (
    <Dialog title="Find a place, a Space or a command" bare onClose={onClose} className="palette" width="40rem" testId="palette">
      <label className="palette-input"><Search aria-hidden /><span className="sr-only">Find</span>
        <input data-autofocus type="text" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={rows[pick] ? `cmd-${rows[pick].id}` : undefined} autoComplete="off" spellCheck={false}
               value={text} placeholder="Place, Space or command" onChange={(e) => { setText(e.target.value); setAt(0); }}
               onKeyDown={(e) => {
                 if (e.key === "ArrowDown") { e.preventDefault(); setAt((pick + 1) % rows.length); }
                 else if (e.key === "ArrowUp") { e.preventDefault(); setAt((pick - 1 + rows.length) % rows.length); }
                 else if (e.key === "Enter" && !e.nativeEvent.isComposing) { e.preventDefault(); run(rows[pick]); }
               }} />
      </label>
      <ul ref={list} id="palette-list" role="listbox" aria-label="Matches" className="palette-list">
        {rows.map((c, i) => (
          // The input keeps the focus and handles the keys; a row only needs the pointer.
          // eslint-disable-next-line jsx-a11y/click-events-have-key-events
          <li key={c.id} id={`cmd-${c.id}`} role="option" aria-selected={i === pick} onPointerMove={() => setAt(i)} onClick={() => run(c)}>
            {c.group === "Go to" ? <Illustration name={c.id} /> : <c.icon aria-hidden />}<span>{c.label}</span>{(!typed || c.group === "Spaces") && (i === 0 || rows[i - 1].group !== c.group) && <small>{c.group}</small>}
          </li>
        ))}
        {!rows.length && <li className="palette-none" role="presentation">Nothing by that name.</li>}
      </ul>
    </Dialog>
  );
}
