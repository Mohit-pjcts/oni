// The message box. What you typed stays: per Space, through a tab change, a reload and a failed send.
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, Loader2, Mic, MicOff, Paperclip, Square, X } from "lucide-react";
import { IconButton } from "@/components/ui/Button";
import { uploadFile, type Attachment } from "@/lib/api";
import { chatBus } from "@/lib/chatBus";
import { isPhone } from "@/lib/phone";
import { recall, remember } from "@/lib/remember";
import { streamApi } from "@/lib/stream";
import type { VoiceControls } from "@/useVoice";
import type { Outgoing } from "./model";
import { AUTO, SpaceChip, spaceLabel } from "./SpaceChip";

interface Draft { text: string; files: Attachment[]; chip: string }
const DRAFTS = "oni-drafts", MAX_FILES = 5;
const empty = (tab: string): Draft => ({ text: "", files: [], chip: tab === "all" ? AUTO : tab });

/** Oni keeps a session ready for ten minutes, so asking again within a few is wasted. */
const WARM_MS = 4 * 60_000, warmed = new Map<string, number>();
function warm(space: string) {
  if (Date.now() - (warmed.get(space) ?? -WARM_MS) < WARM_MS) return;
  warmed.set(space, Date.now());
  // It only makes the first words come sooner, so a failure is nobody's concern; the next focus tries again.
  void streamApi.warm(space).catch(() => warmed.delete(space));
}

export function Composer({ tab, likely, isRunning, voice, onSend, onError }: {
  tab: string;
  /** Where Oni will most likely file a message that names no Space. */
  likely: string;
  isRunning: (space: string) => boolean; voice?: VoiceControls; onSend: (item: Outgoing) => void; onError: (text: string) => void;
}) {
  const [drafts, setDrafts] = useState<Record<string, Draft>>(() => recall(DRAFTS, {}));
  const { text, files, chip } = drafts[tab] ?? empty(tab);
  const [uploading, setUploading] = useState(false), [over, setOver] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null), picker = useRef<HTMLInputElement>(null);
  const edit = useCallback((change: Partial<Draft>) => setDrafts((all) => {
    const next = { ...all, [tab]: { ...(all[tab] ?? empty(tab)), ...change } };
    if (!next[tab].text && !next[tab].files.length && next[tab].chip === empty(tab).chip) delete next[tab];
    remember(DRAFTS, Object.keys(next).length ? next : null);
    return next;
  }), [tab]);

  useEffect(() => { const el = input.current; if (el) { el.style.height = "auto"; el.style.height = `${Math.min(el.scrollHeight, window.innerHeight * 0.3)}px`; } }, [text, tab]);
  useEffect(() => chatBus.on((c) => { if (c.do === "compose") { if (c.text) edit({ text: c.text }); input.current?.focus(); } }), [edit]);

  const target = chip === AUTO ? null : chip;
  const ready = () => warm(target ?? likely);
  const send = () => {
    const body = text.trim();
    if (!body || uploading) return;
    onSend({ key: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, text: body, space: target, files: files.map((f) => f.path), at: Date.now() / 1000, error: null });
    edit(empty(tab));
    // On a phone the keyboard goes away and the map comes back, to show where Oni is going.
    if (isPhone()) input.current?.blur(); else input.current?.focus();
  };
  const attach = async (list: FileList | null) => {
    if (!list?.length) return;
    if (list.length + files.length > MAX_FILES) onError(`A message can carry ${MAX_FILES} files: the first ${MAX_FILES} are attached.`);
    setUploading(true);
    try { const up = await Promise.all([...list].slice(0, MAX_FILES).map(uploadFile)); edit({ files: [...files, ...up].slice(0, MAX_FILES) }); }
    catch (e) { onError(`The file wasn't attached. ${(e as Error).message}`); }
    finally { setUploading(false); if (picker.current) picker.current.value = ""; }
  };
  const stopSpace = target ?? (tab === "all" ? null : tab), running = !!stopSpace && isRunning(stopSpace), live = voice?.phase === "live";

  return (
    <div className="composer" data-testid="composer" data-over={over || undefined} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
         onDrop={(e) => { e.preventDefault(); setOver(false); void attach(e.dataTransfer.files); }}>
      {files.length > 0 && (
        <ul className="composer-files" aria-label="Attached files">
          {files.map((f) => <li key={f.path}><span>{f.filename}</span><button type="button" aria-label={`Remove ${f.filename}`} onClick={() => edit({ files: files.filter((y) => y.path !== f.path) })}><X aria-hidden /></button></li>)}
        </ul>
      )}
      <textarea ref={input} rows={1} value={text} onFocus={ready} onChange={(e) => { ready(); edit({ text: e.target.value }); }} aria-label="Message Oni"
                placeholder={live ? "Talking. You can type too" : tab === "all" ? "Message Oni" : `Message Oni in ${spaceLabel(tab)}`}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
                  else if (e.key === "Escape") input.current?.blur();
                }} />
      <div className="composer-row">
        <SpaceChip value={target} auto={chip === AUTO} allowAuto onChange={(c) => edit({ chip: c })} />
        <span className="composer-actions">
          <input ref={picker} type="file" multiple hidden onChange={(e) => void attach(e.target.files)} />
          <IconButton label="Attach files" onClick={() => picker.current?.click()}>{uploading ? <Loader2 className="spin" aria-hidden /> : <Paperclip aria-hidden />}</IconButton>
          {voice && (
            <IconButton label={live ? "End the call" : "Talk to Oni"} className={live ? "is-live" : ""} aria-pressed={live} disabled={voice.phase === "connecting"} onClick={() => (live ? voice.stop() : voice.start())}>
              {voice.phase === "connecting" ? <Loader2 className="spin" aria-hidden /> : live ? <MicOff aria-hidden /> : <Mic aria-hidden />}
            </IconButton>
          )}
          {running && <IconButton label={`Stop what Oni is doing in ${spaceLabel(stopSpace)}`} onClick={() => void streamApi.stop(stopSpace!).catch((e) => onError((e as Error).message))}><Square aria-hidden /></IconButton>}
          <button type="button" className="send" onClick={send} disabled={!text.trim() || uploading} aria-label="Send" title="Send (Enter)"><ArrowUp aria-hidden /></button>
        </span>
      </div>
    </div>
  );
}
