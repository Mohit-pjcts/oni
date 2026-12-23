// The ground of the main screen: the whole window is the map, and the conversation lies on it. This component owns the map,
// Oni's route on it, and the leader: the line from the live step in the conversation to the place it is happening.
import { Illustration } from "@/components/ui/Illustration";
import { useEffect, useRef, useState, type RefObject } from "react";
import { Locate, Minus, Plus } from "lucide-react";
import type { OniApi } from "@/api";
import { MapView, type MapTheme } from "@/graph/MapView";
import type { LiveBus } from "@/live";
import { streamApi } from "@/lib/stream";
import { useTheme } from "@/lib/theme";
import { isPhone } from "@/lib/phone";
import { Ports, type Port } from "./Ports";
import { mapLink } from "./link";
import { buildAtlas, type Atlas } from "./world";

const REST_MS = 7000;

function readTheme(): MapTheme {
  const css = getComputedStyle(document.documentElement), v = (n: string) => css.getPropertyValue(n).trim(), hex = (n: string) => parseInt(v(n).replace("#", ""), 16);
  // Five named heights, and a step between each: nine tints.
  const rgb = (i: number) => [16, 8, 0].map((b) => (hex(`--land-${i}`) >> b) & 255);
  const land = Array.from({ length: 9 }, (_, i) => { const a = rgb(1 + Math.floor(i / 2)), b = rgb(1 + Math.ceil(i / 2)); return `rgb(${a.map((c, k) => Math.round((c + b[k]) / 2)).join(" ")})`; });
  return { land, contour: hex("--contour"), contourAlpha: Number(v("--contour-alpha")), coast: hex("--coast"),
           link: hex("--map-link"), linkAlpha: Number(v("--map-link-alpha")), node: hex("--map-node"), port: hex("--map-port") };
}

export default function MapStage({ api, bus, column, open, onOpen }: {
  api: OniApi; bus: Pick<LiveBus, "subscribe">; column: RefObject<HTMLElement | null>; open: boolean; onOpen: (open: boolean) => void;
}) {
  const stage = useRef<HTMLDivElement>(null), host = useRef<HTMLDivElement>(null), names = useRef<HTMLDivElement>(null);
  const routeLine = useRef<SVGPathElement>(null), marks = useRef<HTMLDivElement>(null), leader = useRef<SVGPathElement>(null);
  const map = useRef<MapView | null>(null);
  const follow = useRef(true);
  const open_ = useRef(open); open_.current = open;
  const [ports, setPorts] = useState<Port[]>([]);
  const [following, setFollowing] = useState(true);
  const [missing, setMissing] = useState(false), [bare, setBare] = useState(false);
  const { resolvedTheme } = useTheme();
  const recentre = useRef<() => void>(() => {}), reframe = useRef<() => void>(() => {});

  // Child effects run before the theme provider has switched the class, so the colours are read a frame later.
  useEffect(() => { const id = requestAnimationFrame(() => map.current?.setTheme(readTheme())); return () => cancelAnimationFrame(id); }, [resolvedTheme]);

  useEffect(() => { reframe.current(); }, [open]);  // the whole window is the map's, or gives its right side back

  useEffect(() => {
    let dead = false, atlas: Atlas | null = null, view: MapView | null = null;
    let restTimer: ReturnType<typeof setTimeout> | undefined, reload: ReturnType<typeof setTimeout> | undefined;
    let drawnFor = "", went = "", spaceShown: string | null = null;
    const pins = new Map<number, HTMLElement>();
    const setFollow = (on: boolean) => { follow.current = on; setFollowing(on); };

    // ---- the overlay: route, markers, leader. Positions come from the map on every camera frame, so all three stay glued to it ----
    let stops: { nodes: number[]; key: string; n: number; status: string }[] = [], target: { key: string; node: number } | null = null;
    const layout = () => {
      if (!view || !atlas) return;
      // The pins lie above the leader, so they are put away by hand where the words begin.
      const col = column.current?.getBoundingClientRect(), phone = isPhone(), right = col && !phone && !open_.current ? col.left - 4 : Infinity, bottom = col && phone && !open_.current ? col.top - 16 : window.innerHeight - 50;
      for (const [node, el] of pins) { const [x, y] = view.project(node); el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`; el.classList.toggle("is-away", x > right || y > bottom || y < 48); }
      const path = stops.map((s) => s.nodes[0]).filter((n, i, all) => n !== all[i - 1]).map((n) => view!.project(n));
      routeLine.current?.setAttribute("d", path.map(([x, y], i) => {
        if (!i) return `M${x.toFixed(1)} ${y.toFixed(1)}`;
        const [px, py] = path[i - 1], bend = 0.12;  // a slight bow, so going there and back are two lines
        return `Q${((px + x) / 2 + (y - py) * bend).toFixed(1)} ${((py + y) / 2 - (x - px) * bend).toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)}`;
      }).join(""));
      drawLeader();
    };
    const drawLeader = () => {
      const el = leader.current; if (!el) return;
      const from = target && document.querySelector<HTMLElement>(`[data-stop="${CSS.escape(target.key)}"]`), box = from?.getBoundingClientRect();
      const scroller = from?.closest<HTMLElement>("[data-testid=transcript]")?.getBoundingClientRect();
      // On a phone the line would cross the words, so there the matching numbers carry the link alone.
      if (!target || !view || !box || !scroller || box.width === 0 || isPhone()) { el.setAttribute("d", ""); return; }
      const [x, y] = view.project(target.node);
      let cy = box.top + box.height / 2, left = box.left;
      if (cy < scroller.top + 6 || cy > scroller.bottom - 6) {
        // The line has scrolled away, but its question may still be in view: that is what waits, so the leader holds on to it.
        const gate = document.querySelector(`[data-gate="${target.key.split(":")[0]}"] .gate`)?.getBoundingClientRect();
        cy = gate ? Math.max(gate.top, scroller.top) + 30 : 0; left = gate?.left ?? 0;
        if (!gate || cy > Math.min(gate.bottom, scroller.bottom) - 6) { el.setAttribute("d", ""); return; }
      }
      const sx = left - 2, run = Math.max(26, Math.min(90, (sx - x) * 0.22));
      el.setAttribute("d", x > sx - 20 ? "" : `M${sx} ${cy}H${(sx - run).toFixed(1)}L${shorten(sx - run, cy, x, y)}`);
    };
    /** Stop at the edge of the place's ring, not in its middle. */
    const shorten = (ax: number, ay: number, bx: number, by: number) => { const d = Math.hypot(bx - ax, by - ay) || 1, k = Math.max(0, d - 13) / d; return `${(ax + (bx - ax) * k).toFixed(1)} ${(ay + (by - ay) * k).toFixed(1)}`; };

    const goSpace = (id: string | null) => {
      const t = id && atlas!.world.territories.find((x) => x.space === id);
      if (t) view!.goTo(t.nodes, 1100); else view!.overview();
    };
    const sync = () => {
      if (!view || !atlas || !marks.current) return;
      const { route, lit, space } = mapLink.read();
      stops = (route?.stops ?? []).map((s) => ({ key: s.key, n: s.n, status: s.status, nodes: atlas!.find(s.place) })).filter((s) => s.nodes.length).slice(-9);
      const live = route?.running ? stops.at(-1) : undefined, on = lit ? stops.find((s) => s.key === lit) : live;
      target = on ? { key: on.key, node: on.nodes[0] } : null;

      const at = new Map<number, { text: string[]; live: boolean; status: string }>();
      for (const s of stops) for (const [k, node] of s.nodes.entries()) {
        const old = at.get(node) ?? { text: [], live: false, status: s.status };
        if (k === 0) old.text.push(String(s.n));
        at.set(node, { text: old.text, live: old.live || s === on, status: s.status });
      }
      for (const [node, el] of pins) if (!at.has(node)) { el.remove(); pins.delete(node); }
      for (const [node, p] of at) {
        let el = pins.get(node);
        if (!el) { el = document.createElement("i"); marks.current.appendChild(el); pins.set(node, el); }
        el.className = `map-pin${atlas.world.nodes[node]?.kind === "port" ? " is-port" : ""}${p.text.length ? "" : " is-hit"}${p.live ? " is-live" : ""}${p.live && p.status === "pending" ? " is-working" : ""}`;
        const text = p.live ? String(on!.n) : p.text.length > 1 ? `${p.text[0]}–${p.text.at(-1)}` : p.text.join("");
        if (el.textContent !== text) el.textContent = text;
      }
      const lead = on?.key ?? "";
      if (leader.current && lead !== drawnFor) { drawnFor = lead; leader.current.classList.remove("is-drawing"); void leader.current.getBoundingClientRect(); if (lead) leader.current.classList.add("is-drawing"); }
      view.light(on ? [on.nodes[0], ...at.keys()] : stops.length ? stops.map((s) => s.nodes[0]) : []);

      if (space !== spaceShown) { spaceShown = space; setFollow(true); if (!live) goSpace(space); }
      if (live && live.key !== went) { went = live.key; clearTimeout(restTimer); restTimer = undefined; if (follow.current) view.goTo(live.nodes); }
      else if (!route?.running && went) { went = ""; restTimer = setTimeout(() => { restTimer = undefined; if (follow.current) goSpace(mapLink.read().space); }, REST_MS); }
      layout();
    };
    recentre.current = () => { setFollow(true); went = ""; if (mapLink.read().route?.running) sync(); else goSpace(mapLink.read().space); };

    const measure = () => {
      reframe.current = measure;
      const col = column.current?.getBoundingClientRect();
      if (!view || !col?.width || !host.current?.clientWidth) return;  // another page or reading mode is up: the map keeps its place
      stage.current?.style.setProperty("--free", `${col.left}px`);
      const phone = isPhone(), rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      // A notice lies on the map's top corner: the land moves down from under it.
      const status = document.querySelector(".stage-strip")?.getBoundingClientRect().bottom ?? 0;
      const said = Math.max(status, phone || open_.current ? 0 : document.querySelector(".notices")?.getBoundingClientRect().bottom ?? 0);
      view.setInsets(phone ? { top: Math.max(status, 3.75 * rem), left: 8, right: 8, bottom: open_.current ? 9 * rem : Math.max(0, window.innerHeight - col.top) } : { top: Math.max(5 * rem, said), left: 12, right: open_.current ? 12 : Math.max(12, window.innerWidth - col.left + 62), bottom: 5 * rem });
      drawLeader();
    };
    const load = async () => {
      const [vault, agents, spaces] = await Promise.all([api.vaultGraph().catch(() => null), api.agentsGraph().catch(() => null), streamApi.spaces().then((r) => r.spaces).catch(() => [])]);
      if (dead) return;
      if (!vault && !agents) { setMissing(true); return; }
      const col = column.current?.getBoundingClientRect(), phone = isPhone();
      // On a phone the land takes the shape of the opened map: the strip above the conversation only ever shows a part of it.
      const w = phone ? window.innerWidth - 16 : (col?.left ?? window.innerWidth / 2) - 74, h = window.innerHeight - (phone ? 160 : 100);
      // The harbours on both sides take their width from it, so the land itself must be slimmer than the window.
      const next = await buildAtlas(vault, agents, spaces, (h / Math.max(1, w)) * (phone ? 1.6 : 1));
      if (dead || !view) return;
      atlas = next; pins.forEach((el) => el.remove()); pins.clear();
      const hosts = view.setWorld(next.world);
      setPorts(next.world.nodes.flatMap(({ id, label }) => {
        const host = hosts.get(id);
        if (!host || !agents) return [];
        const hub = agents.nodes.find((n) => n.id === id);
        if (!hub) return [];
        const tools = agents.nodes.filter((n) => n.kind === "tool" && n.group === hub.group);
        return [{ host, id, label, group: hub.group, tools: tools.length ? tools : [hub] }];
      }));
      measure(); sync(); view.settle();
      stage.current?.classList.add("is-ready"); setBare(!next.noteIds.length);
    };

    void (async () => {
      let v: MapView;
      try { v = MapView.create(host.current!, names.current!, readTheme()); }
      catch (e) { console.warn("The map cannot be drawn here:", e); setMissing(true); return; }
      view = map.current = v;
      v.onView = layout;
      v.onHand = () => { if (follow.current) setFollow(false); };
      v.onNote = (i) => { if (atlas && i < atlas.noteIds.length) window.location.href = `obsidian://open?path=${encodeURIComponent(`${atlas.root}/${atlas.noteIds[i]}`)}`; };
      v.onTerritory = (t) => { if (t.space) mapLink.pick(t.space); };
      measure();
      await load();
    })();

    const off = mapLink.subscribe(sync);
    const offBus = bus.subscribe((e) => { if (e.type === "vault_touch" && e.data.kind === "write") { clearTimeout(reload); reload = setTimeout(() => void load(), 1500); } });
    const ro = new ResizeObserver(measure);
    for (const el of [column.current, document.querySelector(".notices")]) if (el) ro.observe(el);
    window.addEventListener("scroll", drawLeader, true); window.addEventListener("resize", measure);
    // The transcript grows and folds without scrolling: keep the leader on its line.
    const grow = new MutationObserver(() => requestAnimationFrame(drawLeader));
    if (column.current) grow.observe(column.current, { childList: true, subtree: true });
    return () => {
      dead = true; off(); offBus(); ro.disconnect(); grow.disconnect(); clearTimeout(restTimer); clearTimeout(reload);
      window.removeEventListener("scroll", drawLeader, true); window.removeEventListener("resize", measure);
      view?.destroy(); map.current = null; pins.forEach((el) => el.remove());
    };
  }, [api, bus, column]);

  return (
    <>
      <div ref={stage} className="map-stage" data-testid="map" data-missing={missing || undefined}>
        <div ref={host} className="absolute inset-0" />
        <svg className="map-route" aria-hidden><path ref={routeLine} /></svg>
        <div ref={names} className="map-names" role="group" aria-label="Map of your Spaces" />
        <Ports ports={ports} />
        {bare && <p className="map-empty">No land yet. Every note you or Oni writes in the Vault becomes a place here.</p>}
      </div>
      <svg className="map-leader" aria-hidden><path ref={leader} pathLength={1} /></svg>
      <div ref={marks} className="map-marks" aria-hidden />
      {!missing && (
        <div className="map-tools">
          <button type="button" onClick={() => onOpen(!open)} aria-pressed={open}><Illustration name="map" />{open ? "Back to chat" : "Open the map"}</button>
          {open && <span className="map-tools-zoom">
            <button type="button" onClick={() => map.current?.zoom(1 / 1.5)} aria-label="Zoom out"><Minus aria-hidden /></button>
            <button type="button" onClick={() => map.current?.zoom(1.5)} aria-label="Zoom in"><Plus aria-hidden /></button>
          </span>}
          {!following && <button type="button" onClick={() => recentre.current()}><Locate aria-hidden />Follow Oni</button>}
        </div>
      )}
    </>
  );
}
