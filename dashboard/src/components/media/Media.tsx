// Everything Oni has made: pictures to look at, sound and video to play. The files are only served to this Mac.
import { useState, type SyntheticEvent } from "react";
import { FileBox, FileText, Image as ImageIcon, Music, Video } from "lucide-react";
import type { MediaItem } from "@/api";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Page } from "@/components/ui/Page";
import { Empty, Refresh, Shown } from "@/components/ui/State";
import { oni } from "@/lib/api";
import { usePanelData } from "@/lib/panel";
import { dayTime } from "@/lib/relativeTime";
import { streamApi } from "@/lib/stream";

const KIND: Record<string, { one: string; many: string; icon: typeof FileBox }> = {
  image: { one: "Picture", many: "Pictures", icon: ImageIcon }, audio: { one: "Sound", many: "Sound", icon: Music }, video: { one: "Video", many: "Video", icon: Video }, text: { one: "Text", many: "Text", icon: FileText }, model: { one: "Trained model", many: "Models", icon: FileBox },
};
const kindOf = (m: MediaItem) => KIND[m.kind] ?? { one: "File", many: "Files", icon: FileBox };
const MAKER: Record<string, string> = { codex: "Codex", elevenlabs: "ElevenLabs", runpod: "RunPod" };
const fileName = (m: MediaItem) => m.path.split("/").pop() ?? m.path;

function View({ item, large }: { item: MediaItem; large?: boolean }) {
  const [gone, setGone] = useState(false), Icon = kindOf(item).icon, src = oni.mediaFile(item.path), fail = { onError: (e: SyntheticEvent) => { e.preventDefault(); setGone(true); } };
  if (gone || !["image", "audio", "video"].includes(item.kind)) return <span className="media-none"><Icon aria-hidden />{gone && "Can't be shown here"}</span>;
  if (item.kind === "image") return <img src={src} alt={item.prompt ?? fileName(item)} loading="lazy" {...fail} />;
  // Spoken or generated on request: there is no caption file, so the words it was made from stand beside it.
  // eslint-disable-next-line jsx-a11y/media-has-caption
  if (item.kind === "video") return <video src={src} controls={large} preload="metadata" aria-label={item.prompt ?? fileName(item)} {...fail} />;
  // eslint-disable-next-line jsx-a11y/media-has-caption
  return <span className="media-none"><Icon aria-hidden /><audio src={src} controls preload="none" aria-label={item.prompt ?? fileName(item)} {...fail} /></span>;
}

export default function Media() {
  const [space, setSpace] = useState(""), [kind, setKind] = useState(""), [open, setOpen] = useState<MediaItem | null>(null), [copied, setCopied] = useState(false);
  const panel = usePanelData<{ items: MediaItem[]; spaces: string[]; space: string }>(async () => { const [items, s] = await Promise.all([oni.media(space), streamApi.spaces()]); return { items, spaces: s.spaces.map((x) => x.id), space }; });
  const choose = (v: string) => { setSpace(v); setTimeout(() => void panel.reload(), 0); };
  const kinds = [...new Set(panel.data?.items.map((m) => m.kind) ?? [])];
  return (
    <Page title="Media" line="Pictures, sound and video Oni has made for you." actions={<Refresh panel={panel} />}>
      <Shown panel={panel} what="Your media" rows={2} height="16rem">{({ items, spaces }) => (
        <>
          <div className="media-filters">
            <select className="input" aria-label="Show media from" value={space} onChange={(e) => choose(e.target.value)}><option value="">All Spaces</option><option value="none">No Space</option>{spaces.map((s) => <option key={s} value={s}>{s}</option>)}</select>
            {kinds.length > 1 && <div role="group" aria-label="Kind">{["", ...kinds].map((k) => <button key={k} type="button" className="filter" aria-pressed={kind === k} onClick={() => setKind(k)}>{k ? (KIND[k]?.many ?? "Files") : "Everything"}</button>)}</div>}
          </div>
          {items.length === 0 ? <Empty title={space ? "Nothing made here yet." : "Nothing made yet."}><p>Ask Oni for a picture, a recording or a video, and it is kept here.</p></Empty> : (
            <ul className="media-grid">{items.filter((m) => !kind || m.kind === kind).map((m) => (
              <li key={m.path} className="media-card">
                {m.kind === "audio" ? <div className="media-view"><View item={m} /></div> : <button type="button" className="media-view" aria-label={`Open ${m.prompt ?? fileName(m)}`} onClick={() => { setCopied(false); setOpen(m); }}><View item={m} /></button>}
                <p className="media-prompt">{m.prompt ?? fileName(m)}</p>
                <p className="muted">{[kindOf(m).one, m.engine && `by ${MAKER[m.engine] ?? m.engine}`, m.created_at && dayTime(m.created_at)].filter(Boolean).join(", ")}</p>
                {m.kind === "audio" && <button type="button" className="link" onClick={() => { setCopied(false); setOpen(m); }}>Details</button>}
              </li>
            ))}</ul>
          )}
        </>
      )}</Shown>
      {open && (
        <Dialog title={kindOf(open).one} width="64rem" onClose={() => setOpen(null)}>
          <div className="media-large"><View item={open} large /></div>
          <p>{open.prompt ?? fileName(open)}</p>
          <p className="muted path">{open.path}</p>
          <div className="actions"><Button onClick={() => void navigator.clipboard?.writeText(open.path).then(() => setCopied(true))}>{copied ? "Path copied" : "Copy its path"}</Button><a className="link" href={`${oni.mediaFile(open.path)}&download=true`}>Save a copy</a></div>
        </Dialog>
      )}
    </Page>
  );
}
