// The ground of the main screen: the whole window is the city, and the conversation stands at its right. This component owns the
// city, the markers of Oni's steps, and the line from the live step in the conversation to the building where it is happening.
import { useEffect, useRef, useState, type RefObject } from "react";
import { Building2, Locate, Minus, Plus } from "lucide-react";
import type { OniApi } from "@/api";
import { cityLink } from "@/city/link";
import type { LiveBus } from "@/live";
import { isPhone } from "@/lib/phone";
import { recall, remember, useRemembered } from "@/lib/remember";
import { streamApi } from "@/lib/stream";
import { useTheme } from "@/lib/theme";
import type { CityView } from "./CityView";
import { DAY, NIGHT } from "./colours";
import { buildCity, type CityModel } from "./model";
import type { Line } from "./labels";
import type { Memory } from "./plan";
import type { View } from "./view";

/** How long Oni has to stay somewhere before the camera goes in close: half of its steps are over sooner (measured over a week). */
const DWELL_MS = 550, REST_MS = 7000, PLOTS = "oni-city-plots";
/** Set once this computer has shown that it cannot draw the 3D city: until the page is loaded again it gets the flat plan. */
let weak = false;

/** The 3D city, or the same city as a flat plan on a phone and on weak graphics. Each comes as a file of its own, after the page. */
async function viewFor(flat: boolean, host: HTMLElement, names: HTMLElement, dark: boolean): Promise<View> {
  const look = dark ? NIGHT : DAY;
  if (!flat) try { return (await import("./CityView")).CityView.create(host, names, look); } catch (e) { console.warn("No 3D here, so the city is drawn flat:", e); weak = true; }
  return new (await import("./FlatView")).FlatView(host, names, look);
}

interface Stop { key: string; n: number; status: string; places: number[]; tool: string }

export default function CityStage({ api, bus, column, open, onOpen, onReady }: {
  api: OniApi; bus: Pick<LiveBus, "subscribe">; column: RefObject<HTMLElement | null>; open: boolean; onOpen: (open: boolean) => void; onReady?: (view: CityView) => void;
}) {
  const stage = useRef<HTMLDivElement>(null), host = useRef<HTMLDivElement>(null), names = useRef<HTMLDivElement>(null), marks = useRef<HTMLDivElement>(null), leader = useRef<SVGPathElement>(null), under = useRef<SVGPathElement>(null);
  const city = useRef<View | null>(null), follow = useRef(true), open_ = useRef(open); open_.current = open;
  const recentre = useRef<() => void>(() => {}), reframe = useRef<() => void>(() => {}), ready = useRef(onReady); ready.current = onReady;
  const [following, setFollowing] = useState(true), [missing, setMissing] = useState(false), [bare, setBare] = useState(false);
  const [moving, setMoving] = useRemembered("oni-city-moving", false), moving_ = useRef(moving); moving_.current = moving;
  const [flat, setFlat] = useState(() => weak || isPhone());
  const { resolvedTheme } = useTheme(), dark = useRef(resolvedTheme === "dark"); dark.current = resolvedTheme === "dark";

  useEffect(() => { city.current?.setLook(resolvedTheme === "dark" ? NIGHT : DAY); }, [resolvedTheme]);
  useEffect(() => { city.current?.keepMoving(moving); }, [moving]);
  useEffect(() => { reframe.current(); }, [open]);

  useEffect(() => {
    let dead = false, model: CityModel | null = null, view: View | null = null, reload: ReturnType<typeof setTimeout> | undefined, rest: ReturnType<typeof setTimeout> | undefined, dwell: ReturnType<typeof setTimeout> | undefined;
    let went = "", shown = 0, spaceShown: string | null = null, stops: Stop[] = [], target: { key: string; place: number } | null = null;
    const pins = new Map<number, HTMLElement>();
    const setFollow = (on: boolean) => { follow.current = on; setFollowing(on); };

    // ---- markers and the line, glued to the city on every frame ----
    const layout = () => {
      if (!view) return;
      const col = column.current?.getBoundingClientRect(), right = col?.width && !isPhone() && !open_.current ? col.left - 14 : Infinity;
      view.taken = [];
      for (const [place, el] of pins) {
        const [x, y] = view.project(place), r = el.classList.contains("is-live") ? 13 : el.classList.contains("is-old") ? 4 : 10;
        el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`; el.classList.toggle("is-away", x > right || y < 60);
        view.taken.push({ x: x - r, y: y - r, w: 2 * r, h: 2 * r });
      }
      lead();
    };
    const lead = () => {
      const el = leader.current; if (!el || !view) return;
      const draw = (d: string) => { el.setAttribute("d", d); under.current?.setAttribute("d", d); };
      const none = () => { if (view!.lines.length) { view!.lines = []; view!.makeRoom(); } draw(""); };
      const from = target && document.querySelector<HTMLElement>(`[data-stop="${CSS.escape(target.key)}"]`), box = from?.getBoundingClientRect(), panel = column.current?.getBoundingClientRect();
      const scroller = from?.closest<HTMLElement>("[data-testid=transcript]")?.getBoundingClientRect();
      if (!target || !box?.width || !scroller || !panel || isPhone()) return none();
      let cy = box.top + box.height / 2;
      if (cy < scroller.top + 6 || cy > scroller.bottom - 6) {
        // The step has scrolled away, but its question may still be in view: that is what waits, so the line holds on to it.
        const gate = document.querySelector(`[data-gate="${target.key.split(":")[0]}"] .gate`)?.getBoundingClientRect();
        if (!gate) return none();
        cy = Math.max(gate.top, scroller.top) + 30; if (cy > Math.min(gate.bottom, scroller.bottom) - 6) return none();
      }
      // Straight out of the panel for 12 px, one rounded bend, then to the marker's edge. It starts at the panel, so it can cross no number.
      const [tx, ty] = view.project(target.place), sx = box.left - 3, bx = panel.left - 12, d = Math.hypot(tx - bx, ty - cy) || 1;
      if (tx > bx - 16) return none();
      const ex = tx - ((tx - bx) / d) * 14, ey = ty - ((ty - cy) / d) * 14, b = Math.min(14, d / 2), qx = bx + ((tx - bx) / d) * b, qy = cy + ((ty - cy) / d) * b;
      draw(`M${sx.toFixed(1)} ${cy.toFixed(1)}H${(bx + 8).toFixed(1)}Q${bx.toFixed(1)} ${cy.toFixed(1)} ${qx.toFixed(1)} ${qy.toFixed(1)}L${ex.toFixed(1)} ${ey.toFixed(1)}`);
      const lines: Line[] = [[sx, cy, bx, cy], [bx, cy, ex, ey]], had = view.lines.length; view.lines = lines; if (!had) view.makeRoom();
    };

    const goSpace = (id: string | null) => { if (id) view!.district(id); else view!.overview(); };
    /** The light is there already. The camera first makes sure it can be seen, and goes in close only when Oni stays. */
    const travel = (live: Stop, burst: number[]) => {
      clearTimeout(dwell);
      if (!follow.current) return;
      if (!view!.inSight(live.places[0])) view!.hold(burst.slice(-4));
      dwell = setTimeout(() => { if (follow.current && went === live.key) view!.close(live.places[0]); }, DWELL_MS);
    };
    const sync = () => {
      if (!view || !model || !marks.current) return;
      const { route, lit, space } = cityLink.read();
      stops = (route?.stops ?? []).map((s) => ({ key: s.key, n: s.n, status: s.status, places: model!.find(s.place), tool: s.place.tool })).filter((s) => s.places.length);
      const live = route?.running ? stops.at(-1) : undefined, on = lit ? stops.find((s) => s.key === lit) : live;
      target = on ? { key: on.key, place: on.places[0] } : null;

      const at = new Map<number, { n: number[]; kind: string }>(), recent = new Set(stops.slice(-3).map((s) => s.places[0]));
      for (const s of stops) { const o = at.get(s.places[0]); at.set(s.places[0], { n: [...(o?.n ?? []), s.n], kind: recent.has(s.places[0]) ? "" : "is-old" }); }
      if (on) { for (const p of on.places.slice(1)) if (!at.has(p)) at.set(p, { n: [], kind: "is-hit" }); at.set(on.places[0], { n: [on.n], kind: `is-live${on.status === "pending" ? " is-working" : ""}` }); }
      for (const [place, el] of pins) if (!at.has(place)) { el.remove(); pins.delete(place); }
      for (const [place, p] of at) {
        let el = pins.get(place); if (!el) { el = document.createElement("i"); marks.current.appendChild(el); pins.set(place, el); }
        const cls = `city-mark ${p.kind}`, text = p.kind === "is-old" || p.kind === "is-hit" ? "" : p.n.length > 1 ? `${p.n[0]}–${p.n.at(-1)}` : String(p.n[0] ?? "");
        if (el.className !== cls) el.className = cls; if (el.textContent !== text) el.textContent = text;
      }
      const tool = !!on && on.places[0] >= model.notes, label = on ? (tool ? `${model.names[on.places[0]]} · ${model.toolName(on.tool)}` : model.names[on.places[0]]) : "";
      view.setOni(stops.map((s) => s.places[0]), on ? { place: on.places[0], tool, text: label } : null, !!route?.running && shown === route.id); shown = route?.id ?? 0;

      if (space !== spaceShown) { spaceShown = space; setFollow(true); if (!live) goSpace(space); }
      if (live && live.key !== went) { if (!went) { clearTimeout(rest); } went = live.key; travel(live, stops.map((s) => s.places[0])); }
      else if (!route?.running && went) { went = ""; clearTimeout(dwell); clearTimeout(rest); rest = setTimeout(() => { if (follow.current && !cityLink.read().route?.running) goSpace(cityLink.read().space); }, REST_MS); }
      layout();
    };
    recentre.current = () => { setFollow(true); went = ""; if (cityLink.read().route?.running) sync(); else goSpace(cityLink.read().space); };

    const measure = () => {
      reframe.current = measure;
      const col = column.current?.getBoundingClientRect(); if (!view || !col?.width || !host.current?.clientWidth) return;
      const phone = isPhone(), rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16, said = phone || open_.current ? 0 : document.querySelector(".notices")?.getBoundingClientRect().bottom ?? 0;
      view.setInsets(phone ? { top: 4 * rem, left: 8, right: 8, bottom: open_.current ? 1 * rem : Math.max(0, host.current.getBoundingClientRect().bottom - col.top) } : { top: Math.max(5 * rem, said), left: 16, right: open_.current ? 16 : window.innerWidth - col.left + 20, bottom: 5.5 * rem });
      layout();
    };
    const load = async () => {
      const [vault, agents, spaces] = await Promise.all([api.vaultGraph().catch(() => null), api.agentsGraph().catch(() => null), streamApi.spaces().then((r) => r.spaces).catch(() => [])]);
      if (dead) return;
      if (!vault && !agents) { setMissing(true); return; }
      await document.fonts.ready;  // the names are measured once, so their letters must be here
      if (dead || !view) return;
      model = buildCity(vault, agents, spaces, recall<Memory | null>(PLOTS, null)); if (model.notes) remember(PLOTS, model.plan.memory); pins.forEach((el) => el.remove()); pins.clear();
      measure(); view.setCity(model); sync(); stage.current?.classList.add("is-ready"); setBare(!model.notes); if (!flat) ready.current?.(view as CityView);
    };

    const start = async () => {
      const made = await viewFor(flat, host.current!, names.current!, dark.current).catch((e) => { console.warn("The city cannot be drawn here:", e); return null; });
      if (dead) { made?.destroy(); return; }
      if (!made) { setMissing(true); return; }
      view = city.current = made; view.setLook(dark.current ? NIGHT : DAY);
      view.onView = layout; view.keepMoving(moving_.current); view.onSlow = () => { weak = true; setFlat(true); };
      view.onHand = () => { clearTimeout(dwell); if (follow.current) setFollow(false); };
      view.onNote = (i) => { if (model) window.location.href = `obsidian://open?path=${encodeURIComponent(`${model.root}/${model.ids[i]}`)}`; };
      view.onSpace = (s) => cityLink.pick(s);
      await load();
    };
    void start();

    const off = cityLink.subscribe(sync), offBus = bus.subscribe((e) => { if (e.type === "vault_touch" && e.data.kind === "write") { clearTimeout(reload); reload = setTimeout(() => void load(), 1500); } });
    const ro = new ResizeObserver(measure); for (const el of [column.current, document.querySelector(".notices")]) if (el) ro.observe(el);
    const turned = () => { measure(); setFlat(weak || isPhone()); };
    window.addEventListener("scroll", lead, true); window.addEventListener("resize", turned);
    const grow = new MutationObserver(() => requestAnimationFrame(lead)); if (column.current) grow.observe(column.current, { childList: true, subtree: true });
    return () => {
      dead = true; off(); offBus(); ro.disconnect(); grow.disconnect(); clearTimeout(rest); clearTimeout(dwell); clearTimeout(reload);
      window.removeEventListener("scroll", lead, true); window.removeEventListener("resize", turned);
      view?.destroy(); city.current = null; pins.forEach((el) => el.remove());
    };
  }, [api, bus, column, flat]);

  return (
    <>
      <div ref={stage} className="city" data-testid="city" data-missing={missing || undefined}>
        <div ref={host} className="absolute inset-0" />
        <div ref={names} className="city-names" role="group" aria-label="City of your notes" />
        {bare && <p className="city-empty">No buildings yet. Every note you or Oni writes in the Vault becomes one.</p>}
      </div>
      <svg className="city-leader" aria-hidden><path ref={under} /><path ref={leader} /></svg>
      <div ref={marks} className="city-marks" aria-hidden />
      {!missing && (
        <div className="city-tools">
          <button type="button" onClick={() => onOpen(!open)} aria-pressed={open}><Building2 aria-hidden />{open ? "Back to chat" : "Open the city"}</button>
          <span><button type="button" onClick={() => city.current?.zoom(1 / 1.5)} aria-label="Zoom out"><Minus aria-hidden /></button><button type="button" onClick={() => city.current?.zoom(1.5)} aria-label="Zoom in"><Plus aria-hidden /></button></span>
          {!following && <button type="button" onClick={() => recentre.current()}><Locate aria-hidden />Follow Oni</button>}
          {!flat && <label><input type="checkbox" role="switch" checked={moving} onChange={(e) => setMoving(e.target.checked)} />Keep the city moving</label>}
        </div>
      )}
      {!open && <ChatEdge />}
    </>
  );
}

/** The chat's left edge: drag it, or use the arrow keys; two clicks bring the normal width back. */
function ChatEdge() {
  const [width, setWidth] = useRemembered<number | null>("oni-chat-width", null);
  useEffect(() => { const s = document.documentElement.style; if (width) s.setProperty("--chat", `${width}px`); else s.removeProperty("--chat"); }, [width]);
  const fit = (w: number) => Math.round(Math.max(480, Math.min(760, window.innerWidth * 0.7, w))), now = () => document.querySelector(".column")!.getBoundingClientRect().width;
  return (
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- a separator that can be moved is a control (ARIA: focusable separator)
    <div className="chat-edge" role="separator" aria-orientation="vertical" aria-label="Width of the chat" tabIndex={0} title="Drag to change the width, double-click for the normal width"
      onPointerDown={(e) => { e.preventDefault(); e.currentTarget.setPointerCapture(e.pointerId); }}
      onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) setWidth(fit(window.innerWidth - e.clientX)); }}
      onKeyDown={(e) => { const by = e.key === "ArrowLeft" ? 24 : e.key === "ArrowRight" ? -24 : 0; if (by) { e.preventDefault(); setWidth(fit(now() + by)); } }}
      onDoubleClick={() => setWidth(null)} />
  );
}
