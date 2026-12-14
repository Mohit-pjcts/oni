import { useEffect, useRef, useState } from "react";
import { Crosshair, Maximize2, Minimize2, Scan } from "lucide-react";
import type { OniApi } from "../api";
import type { LiveBus } from "../live";
import { vaultActions, vaultIndex } from "../graph/activity";
import { GraphView, type GNode } from "../graph/engine";
import { layoutFor } from "../graph/layoutCache";
import { groupColor, READ, SEARCH, WRITE } from "../graph/palette";
import { usePane } from "./SplitView";

const radiusOf = (degree: number) => Math.min(14, 2.2 + Math.sqrt(degree) * 0.9);
const obsidianUrl = (root: string, id: string) => `obsidian://open?path=${encodeURIComponent(`${root}/${id}`)}`;

/** Pane A: the whole Vault as a graph, with the notes Oni searches and reads lighting up as it works. */
export function VaultPane({ api, bus, scope }: { api: OniApi; bus: Pick<LiveBus, "subscribe">; scope?: string | null }) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<GraphView | null>(null);
  const follow = useRef(true);
  const lastRead = useRef(-1);
  const pane = usePane("a");
  const [follows, setFollows] = useState(true);
  const [info, setInfo] = useState<{ notes: number; links: number } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const setFollow = (on: boolean) => { follow.current = on; setFollows(on); };
  const toggleFollow = () => {
    const on = !follows;
    setFollow(on);
    if (on) { if (lastRead.current >= 0) view.current?.focus(lastRead.current); else view.current?.fit(600); }
  };
  useEffect(() => { const t = setTimeout(() => view.current?.fit(450), 80); return () => clearTimeout(t); }, [pane.maximized]);

  useEffect(() => {
    let dead = false;
    let unsub = () => {};
    const el = host.current!;

    const load = async (g: GraphView, first: boolean) => {
      const data = await api.vaultGraph();
      if (dead) return null;
      const nodes: GNode[] = data.nodes.map((n) => ({ id: n.id, label: n.title, r: radiusOf(n.degree), color: groupColor(n.folder || "·") }));
      // Roomy on purpose: longer links and stronger repulsion than the first version, which read as cramped. The aspect
      // makes the graph grow to fill the pane's shape.
      const aspect = Math.round((el.clientHeight / Math.max(1, el.clientWidth)) * 4) / 4;
      const tune = { linkDistance: 46, charge: -85, aspect };
      const xy = await layoutFor("vault", `${data.version}|v4|a${aspect}`, data.nodes.map((n) => n.id), data.links, nodes.map((n) => n.r), tune);
      if (dead) return null;
      g.setData({ nodes, links: data.links, xy, tune }, first);
      if (first) setInfo({ notes: data.nodes.length, links: data.links.length });
      return data;
    };

    (async () => {
      const g = await GraphView.create(el);
      if (dead) { g.destroy(); return; }
      view.current = g;
      g.onUserMove = () => setFollow(false);
      try {
        let data = await load(g, true);
        if (!data) return;
        let index = vaultIndex(data);
        g.onNodeClick = (i) => { const n = data!.nodes[i]; window.location.href = obsidianUrl(data!.root, n.id); };
        let reloading = false;
        const working = new Set<string>();  // threads with a turn in flight: the graph drifts while any is
        let calm: ReturnType<typeof setTimeout> | undefined;
        const unbusy = bus.subscribe((e) => {
          const tid = String(e.data.thread_id ?? "");
          if (e.type === "turn_started") { working.add(tid); clearTimeout(calm); g.breathe(true); }
          else if (e.type === "result" || e.type === "error") { working.delete(tid); if (!working.size) { clearTimeout(calm); calm = setTimeout(() => g.breathe(false), 1500); } }
        });
        const unreads = bus.subscribe((e) => {
          const a = vaultActions(e, index);
          if (!a) return;
          if (a.kind === "search") {
            a.nodes.forEach((i) => g.glow(i, { color: SEARCH, peak: 0.7, hold: 2600, decay: 5200 }));
          } else if (a.kind === "read") {
            for (const i of a.nodes) {
              g.glow(i, { color: READ, ring: true, label: true, hold: 5200, decay: 9000 });
              if (lastRead.current >= 0) g.trail(lastRead.current, i, READ);
              lastRead.current = i;
            }
            if (follow.current) g.focus(a.nodes[a.nodes.length - 1]);
          } else {
            a.nodes.forEach((i) => g.glow(i, { color: WRITE, ring: true, label: true, hold: 5200, decay: 9000 }));
          }
          if (a.kind === "write" && !reloading) {  // a new note may have joined the graph: refresh once things settle
            reloading = true;
            setTimeout(async () => { const fresh = await load(g, false).catch(() => null); if (fresh) { data = fresh; index = vaultIndex(fresh); } reloading = false; }, 1500);
          }
        });
        unsub = () => { unbusy(); unreads(); clearTimeout(calm); };
      } catch (err) { setError((err as Error).message); }
    })();

    return () => { dead = true; unsub(); view.current?.destroy(); view.current = null; };
  }, [api, bus]);

  return (
    <div className="relative h-full w-full overflow-hidden" data-testid="vault-pane">
      <div ref={host} className="absolute inset-0" />
      <div className="pointer-events-none absolute left-3 top-2.5 font-mono text-[0.68rem] tracking-wide text-paper/70">
        VAULT{info ? ` · ${info.notes} notes · ${info.links.toLocaleString()} links` : ""}{scope && ` · ${scope}`}
      </div>
      {error && <div className="absolute inset-x-4 top-9 rounded-md border border-alarm/40 bg-alarm/10 px-3 py-2 text-xs text-alarm">{error === "GET /vault/graph -> 403" ? "The Vault graph is only available on this Mac." : error}</div>}
      <div className="absolute bottom-3 right-3 flex gap-2">
        <button type="button" onClick={() => view.current?.fit(500)} aria-label="Fit the whole graph" title="Fit the whole graph" className="glass-chip"><Scan className="size-3.5" /></button>
        <button type="button" onClick={pane.toggle} aria-label={pane.maximized ? "Restore" : "Full screen"} title={pane.maximized ? "Restore (Esc)" : "Full screen"} className="glass-chip">
          {pane.maximized ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
        </button>
        <button type="button" onClick={toggleFollow} aria-pressed={follows} aria-label="Follow Oni" title={follows ? "The camera follows the notes Oni reads. Drag or zoom to take over." : "Click to let the camera follow Oni again"} className={`glass-chip ${follows ? "glass-chip-on" : ""}`}>
          <Crosshair className="size-3.5" /> {follows ? "following Oni" : "follow Oni"}
        </button>
      </div>
      <div className="pointer-events-none absolute bottom-2.5 left-3 flex items-center gap-3 font-mono text-[0.62rem] text-paper/60">
        <span><i className="mr-1 inline-block size-1.5 rounded-full" style={{ background: "#7cc4ff" }} />searched</span>
        <span><i className="mr-1 inline-block size-1.5 rounded-full" style={{ background: "#b9a6ff" }} />read</span>
        <span><i className="mr-1 inline-block size-1.5 rounded-full" style={{ background: `#${WRITE.toString(16)}` }} />written</span>
      </div>
    </div>
  );
}
