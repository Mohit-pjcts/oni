// Builds the map's world from the two graphs the backend serves: the Vault (land) and Oni's tools (harbours).
import type { AgentGraphData, VaultGraphData } from "@/api";
import { boundsOf, harbours, survey, type AtlasInput, type Survey } from "@/graph/atlas";
import type { MapNode, Territory, World } from "@/graph/MapView";
import { shortTool } from "@/lib/stream";
import type { Place } from "./link";

/** Toolboxes by the name a person would use. Anything new shows its own name. */
const PORTS: Record<string, string> = {
  builtin: "Files & shell", vault: "Note keeper", conversation: "Past chats", misc: "Notify", codex: "Codex", elevenlabs: "Voice & sound", runpod: "RunPod",
  mac: "Mac apps", google: "Gmail & Google", board: "Board", schedule: "Calendar", task: "Scheduled", stage: "Screens", phone: "Phone", runpod_volume: "RunPod files", researcher: "The web",
};
/** Heights of the contour lines, in overlapping notes. */
const LEVELS = [0.4, 0.75, 1.15, 1.6, 2.1, 2.7, 3.4, 4.2, 5.1];
const KEY = "oni-atlas-v6";

export interface Atlas { world: World; find: (p: Place) => number[]; root: string; noteIds: string[] }

function surveyInWorker(job: Survey): Promise<ReturnType<typeof survey>> {
  if (typeof Worker === "undefined") return Promise.resolve(survey(job));
  return new Promise((resolve) => {
    const w = new Worker(new URL("../../graph/atlasWorker.ts", import.meta.url), { type: "module" });
    w.onmessage = (e: MessageEvent<ReturnType<typeof survey>>) => { resolve(e.data); w.terminate(); };
    w.onerror = () => { w.terminate(); resolve(survey(job)); };
    w.postMessage(job);
  });
}

/** Positions from the last visit when nothing changed; otherwise laid out again, starting from them. */
async function ground(ids: string[], version: string, input: Omit<AtlasInput, "seed">, weight: number[]): Promise<ReturnType<typeof survey>> {
  let old: { version: string; ids: string[]; xy: number[] } | null = null;
  try { old = JSON.parse(localStorage.getItem(KEY) ?? "null"); } catch { /* no saved map */ }
  if (old?.version === version && old.ids.length === ids.length) return surveyInWorker({ input, known: Float32Array.from(old.xy), weight, levels: LEVELS });
  const sameShape = old && old.version.split("|")[1] === version.split("|")[1];
  const at = new Map(sameShape ? old!.ids.map((id, i) => [id, i]) : []);
  const seed = at.size ? ids.flatMap((id) => { const i = at.get(id); return i === undefined ? [NaN, NaN] : [old!.xy[2 * i], old!.xy[2 * i + 1]]; }) : null;
  const done = await surveyInWorker({ input: { ...input, seed }, known: null, weight, levels: LEVELS });
  try { localStorage.setItem(KEY, JSON.stringify({ version, ids, xy: Array.from(done.xy, (v) => Math.round(v * 10) / 10) })); } catch { /* storage full: laid out again next time */ }
  return done;
}

const folderOf = (id: string) => id.split("/").slice(0, -1).join("/");
const stem = (id: string) => id.split("/").pop()!.replace(/\.md$/, "");

export async function buildAtlas(vault: VaultGraphData | null, agents: AgentGraphData | null, spaces: { id: string; note: string }[], aspect: number): Promise<Atlas> {
  const notes = vault?.nodes ?? [];
  // A note belongs to the Space whose home folder it is in; the rest go by their folder, two levels deep.
  const homes = spaces.map((s) => ({ id: s.id, dir: folderOf(s.note) })).filter((h) => h.dir.includes("/") || !spaces.some((o) => o.id !== h.id && folderOf(o.note) === h.dir)).sort((a, b) => b.dir.length - a.dir.length);
  const regionOf = (id: string) => { const h = homes.find((x) => x.dir && id.startsWith(`${x.dir}/`)); return h ? h.dir : folderOf(id).split("/").slice(0, 2).join("/"); };
  const regions = notes.map((n) => regionOf(n.id)), size = new Map<string, number>();
  for (const r of regions) size.set(r, (size.get(r) ?? 0) + 1);
  const keys = [...size.keys()].sort((a, b) => size.get(b)! - size.get(a)! || a.localeCompare(b)), place = new Map(keys.map((k, i) => [k, i]));
  const group = regions.map((r) => place.get(r)!), members = keys.map(() => [] as number[]);
  group.forEach((g, i) => members[g].push(i));
  const shape = Math.round(aspect * 4) / 4;
  const input = { n: notes.length, links: vault?.links ?? [], group, groups: keys.length, aspect: shape };
  const { xy: land, relief } = await ground(notes.map((n) => n.id), `${vault?.version}|${shape}|${keys.length}`, input, notes.map((n) => 0.75 + Math.min(0.7, n.degree * 0.05)));

  const homeNotes = new Set(spaces.map((s) => s.note));
  const nodes: MapNode[] = notes.map((n) => ({ id: n.id, label: n.title.replace(/^.* — Working Log$/, "Working Log"), kind: homeNotes.has(n.id) ? "home" : "note", r: homeNotes.has(n.id) ? 4.2 : Math.min(4.6, 1.5 + Math.sqrt(n.degree) * 0.42) }));
  const territories: Territory[] = keys.map((k, g) => {
    const home = homes.find((h) => h.dir === k);
    return { id: k, label: home?.id ?? (k.split("/").pop() || "Loose notes"), space: home?.id ?? null, nodes: members[g] };
  }).filter((t) => t.nodes.length > 1);

  // The harbours, spread along the coast, each with its tools on short piers pointing out to sea.
  const xy = Array.from(land), piers: [number, number][] = [], portOf = new Map<string, number>();
  const boxes = (agents?.nodes ?? []).filter((n) => n.kind === "toolbox" || n.kind === "subagent");
  const landBox = notes.length ? boundsOf(land, 26) : { x0: -190, y0: -190 * Math.max(0.6, shape), x1: 190, y1: 190 * Math.max(0.6, shape) };
  harbours(landBox, boxes.length).forEach((at, k) => {
    const hub = boxes[k], tools = agents!.nodes.filter((n) => n.kind === "tool" && n.group === hub.group);
    const steep = Math.sin(at.angle), out = Math.abs(steep) > 0.7 ? Math.sign(steep) * (18 + Math.floor((tools.length - 1) / 9) * 7) : undefined;
    const i = nodes.push({ id: hub.id, label: PORTS[hub.group] ?? hub.label, kind: "port", r: 3.1, out }) - 1;
    xy.push(at.x, at.y); portOf.set(hub.id, i);
    tools.forEach((t, j) => {
      const per = 9, ring = Math.floor(j / per), here = Math.min(per, tools.length - ring * per), spread = Math.min(2.1, 0.34 * here);
      const a = at.angle + (here === 1 ? 0 : ((j % per) / (here - 1) - 0.5) * spread), r = 15 + ring * 7;
      const leaf = nodes.push({ id: t.id, label: `${shortTool(t.label).replace(/_/g, " ")}`, kind: "tool", r: 1.15 }) - 1;
      xy.push(at.x + r * Math.cos(a), at.y + r * Math.sin(a)); piers.push([i, leaf]); portOf.set(t.id, i); portOf.set(t.label, i);
    });
  });

  const byId = new Map(notes.map((n, i) => [n.id, i])), byTitle = new Map(notes.map((n, i) => [stem(n.id).toLowerCase(), i]));
  const findNote = (p: string) => byId.get(p) ?? (vault && p.startsWith(vault.root) ? byId.get(p.slice(vault.root.length + 1)) : undefined) ?? byTitle.get(stem(p).toLowerCase());
  const find = (p: Place) => {
    const hits = p.notes.map(findNote).filter((i): i is number => i !== undefined);
    if (hits.length) return hits;
    const port = portOf.get(p.tool) ?? portOf.get(shortTool(p.tool)) ?? portOf.get("box:builtin");
    return port === undefined ? [] : [port];
  };
  const world: World = { nodes, xy: Float32Array.from(xy), links: vault?.links ?? [], piers, territories, box: boundsOf(xy, 20), relief };
  return { world, find, root: vault?.root ?? "", noteIds: notes.map((n) => n.id) };
}
