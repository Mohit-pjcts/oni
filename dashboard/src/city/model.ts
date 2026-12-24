// Turns what the backend serves (the Vault's graph, Oni's tools, the Spaces) into a city, and finds the building a step belongs to.
import type { AgentGraphData, VaultGraphData } from "@/api";
import type { Place } from "@/components/map/link";
import { shortTool } from "@/lib/stream";
import { planCity, type CityPlan, type DistrictIn } from "./plan";
import { TOWERS } from "./shapes";

/** A place Oni can be: first the notes, in the Vault's order, then the towers of downtown. */
export interface CityModel {
  plan: CityPlan; names: string[]; ids: string[]; notes: number; root: string; near: number[][];
  find: (p: Place) => number[]; toolName: (tool: string) => string;
}
export type SizedVault = Omit<VaultGraphData, "nodes"> & { nodes: (VaultGraphData["nodes"][number] & { size?: number })[] };

const folderOf = (id: string) => id.split("/").slice(0, -1).join("/");
const stem = (id: string) => id.split("/").pop()!.replace(/\.md$/, "");
/** A folder with fewer notes than this is no district of its own. */
const FEW = 4;

export function buildCity(vault: SizedVault | null, agents: AgentGraphData | null, spaces: { id: string; note: string }[]): CityModel {
  const notes = vault?.nodes ?? [];
  // A note belongs to the Space whose home folder it is in; the rest go by their folder, two levels deep.
  const homes = spaces.map((s) => ({ id: s.id, dir: folderOf(s.note) })).filter((h) => h.dir.includes("/") || !spaces.some((o) => o.id !== h.id && folderOf(o.note) === h.dir)).sort((a, b) => b.dir.length - a.dir.length);
  const regions = new Map<string, number[]>();
  notes.forEach((n, i) => { const h = homes.find((x) => x.dir && n.id.startsWith(`${x.dir}/`)), r = h ? h.dir : folderOf(n.id).split("/").slice(0, 2).join("/"); regions.set(r, [...(regions.get(r) ?? []), i]); });
  const loose: number[] = [], districts: DistrictIn[] = [];
  for (const [dir, own] of regions) {
    const home = homes.find((h) => h.dir === dir);
    if (!home && own.length < FEW) loose.push(...own);
    else districts.push({ id: dir, label: home?.id ?? (dir.split("/").pop() || "Loose notes"), space: home?.id ?? null, notes: own });
  }
  if (loose.length) districts.push({ id: "~loose", label: "Loose notes", space: null, notes: loose });
  districts.sort((a, b) => b.notes.length - a.notes.length || a.id.localeCompare(b.id));

  const homeNotes = new Set(spaces.map((s) => s.note));
  const plan = planCity(notes.map((n) => ({ id: n.id, degree: n.degree, size: n.size ?? 5500, home: homeNotes.has(n.id) })), districts);
  const near = notes.map(() => [] as number[]);
  for (const [a, b] of vault?.links ?? []) { near[a]?.push(b); near[b]?.push(a); }

  const towerOf = new Map(TOWERS.flatMap((t, i) => t.groups.map((g) => [g, notes.length + i] as const))), tools = new Map<string, number>(), desk = towerOf.get("misc")!, files = towerOf.get("builtin")!, web = towerOf.get("researcher")!;
  for (const n of agents?.nodes ?? []) if (n.kind === "tool") { const at = towerOf.get(n.group) ?? desk; tools.set(n.label, at); tools.set(shortTool(n.label), at); if (n.tool_name) tools.set(n.tool_name, at); }
  const byId = new Map(notes.map((n, i) => [n.id, i])), byTitle = new Map(notes.map((n, i) => [stem(n.id).toLowerCase(), i]));
  const findNote = (p: string) => byId.get(p) ?? (vault && p.startsWith(vault.root) ? byId.get(p.slice(vault.root.length + 1)) : undefined) ?? byTitle.get(stem(p).toLowerCase());
  const find = (p: Place) => {
    const hits = p.notes.map(findNote).filter((i): i is number => i !== undefined);
    if (hits.length) return hits;
    if (/^(researcher|WebSearch|WebFetch)/.test(p.tool)) return [web];
    return [tools.get(p.tool) ?? tools.get(shortTool(p.tool)) ?? (/^mcp__/.test(p.tool) ? desk : files)];
  };
  return {
    plan, near, find, notes: notes.length, root: vault?.root ?? "", ids: notes.map((n) => n.id),
    names: [...notes.map((n) => n.title.replace(/^.* — Working Log$/, "Working Log")), ...TOWERS.map((t) => t.label)],
    toolName: (tool) => shortTool(tool.replace(/^researcher:/, "")).split(":").pop()!.replace(/([a-z])([A-Z])/g, "$1 $2").replace(/_/g, " ").toLowerCase(),
  };
}
