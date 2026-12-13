import { useEffect, useRef, useState } from "react";
import { Maximize2 } from "lucide-react";
import type { AgentGraphData, OniApi } from "../api";
import type { LiveBus } from "../live";
import { AgentTracker } from "../graph/activity";
import { GraphView, type GlowHandle, type GNode } from "../graph/engine";
import { layoutFor } from "../graph/layoutCache";
import { AMBER, FAIL, groupColor, READ, SUBAGENT, SUPERVISOR } from "../graph/palette";

const SIZE = { supervisor: 15, subagent: 9, toolbox: 5.5, tool: 2.6 } as const;

function style(n: AgentGraphData["nodes"][number]): GNode {
  const color = n.kind === "supervisor" ? SUPERVISOR : n.kind === "subagent" ? SUBAGENT : groupColor(n.group, n.kind === "toolbox" ? 0.78 : 0.6, n.kind === "toolbox" ? 0.55 : 0.4);
  return { id: n.id, label: n.kind === "tool" ? n.label : n.label, r: SIZE[n.kind], color, kind: n.kind, pinned: n.kind !== "tool" };
}

// Hubs sit well out from Oni and their tools close around them, so the toolbox names have room.
const linkLength = (a: AgentGraphData["nodes"][number], b: AgentGraphData["nodes"][number]) =>
  a.kind === "supervisor" ? (b.kind === "toolbox" ? 78 : 58) : b.kind === "tool" ? (a.kind === "subagent" ? 28 : 22) : 40;

const versionOf = (g: AgentGraphData) => `v2:${g.nodes.length}:${g.nodes.reduce((h, n) => (h * 31 + n.id.length + n.id.charCodeAt(n.id.length - 1)) | 0, 7)}`;

/** Pane B: Oni, its subagents and every tool grouped by toolbox, with the active agent and tool lit in real time. */
export function AgentPane({ api, bus }: { api: OniApi; bus: LiveBus }) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<GraphView | null>(null);
  const [working, setWorking] = useState<string[]>([]);
  const [count, setCount] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let dead = false;
    let unsub = () => {};
    const el = host.current!;
    (async () => {
      const g = await GraphView.create(el, undefined, { linkDistance: 30, charge: -60 });
      if (dead) { g.destroy(); return; }
      view.current = g;
      try {
        const data = await api.agentsGraph();
        if (dead) return;
        const index = new Map(data.nodes.map((n, i) => [n.id, i]));
        const nodes = data.nodes.map(style);
        const links = data.links.map(([a, b]) => [index.get(a)!, index.get(b)!] as [number, number]);
        const linkDistance = data.links.map(([a, b]) => linkLength(data.nodes[index.get(a)!], data.nodes[index.get(b)!]));
        const xy = await layoutFor("agents", versionOf(data), data.nodes.map((n) => n.id), links, nodes.map((n) => n.r), { linkDistance, charge: -60 });
        if (dead) return;
        // The pane is wider than tall: stretch the (cached, shape-neutral) layout sideways so hubs and their labels get room.
        const wide = Float32Array.from(xy, (v, k) => (k % 2 === 0 ? v * 1.45 : v));
        g.setData({ nodes, links, xy: wide });
        setCount(data.nodes.filter((n) => n.kind === "tool").length);

        const tracker = new AgentTracker(data);
        const handles = new Map<string, GlowHandle>();
        let turn: GlowHandle | null = null, approval: GlowHandle | null = null;
        const oni = index.get("oni")!;
        const label = (nodeId: string) => data.nodes[index.get(nodeId)!].label;

        unsub = bus.subscribe((e) => {
          for (const a of tracker.handle(e)) {
            if (a.type === "turn") {
              turn?.release(); turn = null;
              if (a.on) turn = g.glow(oni, { color: SUPERVISOR, sustain: true, peak: 0.85 });
              else { handles.forEach((h) => h.release()); handles.clear(); approval?.release(); approval = null; setWorking([]); }  // a turn is over: nothing may stay lit
            } else if (a.type === "approval") {
              approval?.release(); approval = null;
              if (a.on) approval = g.glow(oni, { color: AMBER, sustain: true, ring: true, label: true });
            } else if (a.type === "start") {
              const ids = a.path.map((id) => index.get(id)).filter((i): i is number => i !== undefined);
              const target = index.get(a.nodeId);
              if (target === undefined) continue;
              g.flow(ids, a.nodeId === "researcher" || a.path[0] !== "oni" ? SUBAGENT : READ);
              handles.set(a.callId, g.glow(target, { color: data.nodes[target].kind === "subagent" ? SUBAGENT : READ, sustain: true, ring: true, label: true }));
              setWorking((w) => [...w, label(a.nodeId)]);
            } else {
              handles.get(a.callId)?.release(); handles.delete(a.callId);
              const target = index.get(a.nodeId);
              if (!a.ok && target !== undefined) g.glow(target, { color: FAIL, hold: 2200, decay: 2600, ring: true, label: true });
              setWorking((w) => { const k = w.indexOf(label(a.nodeId)); return k < 0 ? w : [...w.slice(0, k), ...w.slice(k + 1)]; });
            }
          }
        });
      } catch (err) { setError((err as Error).message); }
    })();
    return () => { dead = true; unsub(); view.current?.destroy(); view.current = null; };
  }, [api, bus]);

  return (
    <div className="relative h-full w-full overflow-hidden" data-testid="agent-pane">
      <div ref={host} className="absolute inset-0" />
      <div className="pointer-events-none absolute left-3 top-2.5 font-mono text-[0.68rem] tracking-wide text-paper/70">
        AGENTS{count !== null ? ` · ${count} tools` : ""}
      </div>
      {working.length > 0 && (
        <div className="pointer-events-none absolute right-3 top-2.5 max-w-[60%] truncate font-mono text-[0.68rem] text-accent-signal" aria-live="polite">
          working: {working.slice(-3).join(", ")}
        </div>
      )}
      {error && <div className="absolute inset-x-4 top-9 rounded-md border border-alarm/40 bg-alarm/10 px-3 py-2 text-xs text-alarm">{error === "GET /agents/graph -> 403" ? "The agent graph is only available on this Mac." : error}</div>}
      <div className="absolute bottom-2.5 right-2.5">
        <button type="button" onClick={() => view.current?.fit(500)} aria-label="Fit graph" className="glass-chip"><Maximize2 className="size-3.5" /></button>
      </div>
    </div>
  );
}
