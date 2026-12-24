// What the pretend backend serves. The layout comes from public/real.local.json when that file is there (it is never committed),
// under its real names or under made-up ones; without it a made-up Vault stands in.
import type { AgentGraphData } from "@/api";
import type { SizedVault } from "@/city/model";
import { chance } from "@/city/plan";
import { TOWERS } from "@/city/towers";

export interface Data { vault: SizedVault; agents: AgentGraphData; spaces: { id: string; note: string }[] }

const SPACES = ["Harbour House", "Night Market", "Field Notes", "Tidewater", "Paper Trail", "Long Table", "Copper Line", "Quiet Hours", "North Quay", "Second Draft", "Open Studio", "Slow Kitchen", "Lantern", "Blue Hour", "Old Maps", "Small Repairs"];
const FIRST = ["Ferry", "Garden", "Signal", "Copper", "Winter", "Market", "Paper", "River", "Studio", "Archive", "Lamp", "Window", "Harbour", "Cedar", "Atlas", "Morning", "Granite", "Linen", "Orchard", "Tide", "Summit", "Marble", "Workshop", "Bridge"];
const LAST = ["plan", "ideas", "costs", "timeline", "sketches", "sources", "outline", "questions", "decisions", "interview", "checklist", "review", "budget", "draft", "references", "schedule", "materials", "lessons", "follow-up", "summary"];

function standIn(): Data {
  const nodes: SizedVault["nodes"] = [], links: [number, number][] = [], spaces: Data["spaces"] = [], sizes = [150, 120, 62, 44, 38, 32, 28, 22, 18, 16, 14, 12, 10];
  sizes.forEach((n, s) => { const first = nodes.length; for (let i = 0; i < n; i++) { nodes.push({ id: `Spaces/${s}/${i}.md`, title: `${s} ${i}`, folder: `Spaces/${s}`, degree: 0, size: Math.round(900 + 26_000 * chance(`${s}.${i}`) ** 3) }); if (i) for (let k = 0; k < 1 + 4 * chance(`${s}.${i}`, 2); k++) links.push([first + i, first + Math.floor(i * chance(`${s}.${i}.${k}`, 3) ** 2.4)]); } spaces.push({ id: SPACES[s], note: `Spaces/${s}/0.md` }); });
  for (const [a, b] of links) { nodes[a].degree++; nodes[b].degree++; }
  const agents: AgentGraphData = { links: [], nodes: TOWERS.flatMap((t) => t.groups.map((g) => ({ id: `box:${g}`, kind: "toolbox" as const, label: g, group: g }))) };
  return { vault: { version: "made-up", root: "/Vault", nodes, links }, agents, spaces };
}

/** The same city under other names, for pictures that somebody else may see. */
function renamed(d: Data): Data {
  const folder = new Map<string, string>(), used = new Set<string>(), dirs = [...d.spaces.map((s) => s.note.split("/").slice(0, -1).join("/")), ...new Set(d.vault.nodes.map((n) => n.id.split("/").slice(0, -1).slice(0, 2).join("/")).filter(Boolean))];
  const spaceName = new Map(d.spaces.map((s, i) => [s.id, SPACES[i % SPACES.length]]));
  for (const dir of dirs) if (!folder.has(dir)) folder.set(dir, `Vault/${folder.size < d.spaces.length ? SPACES[folder.size] : `${FIRST[(folder.size * 7) % FIRST.length]} shelf`}`);
  const known = [...folder.keys()].sort((a, b) => b.length - a.length), ids = new Map<string, string>();
  const nodes = d.vault.nodes.map((n, i) => {
    let k = i, title = ""; do { title = `${FIRST[Math.floor(chance(`${k}`, 1) * FIRST.length)]} ${LAST[Math.floor(chance(`${k}`, 2) * LAST.length)]}${k === i ? "" : ` ${k % 9 + 2}`}`; k += 997; } while (used.has(title)); used.add(title);
    const dir = known.find((f) => n.id.startsWith(`${f}/`)), id = `${dir ? folder.get(dir) : "Vault"}/${title}.md`; ids.set(n.id, id);
    return { ...n, id, title, folder: id.split("/").slice(0, -1).join("/") };
  });
  return { agents: d.agents, vault: { ...d.vault, nodes }, spaces: d.spaces.map((s) => ({ id: spaceName.get(s.id)!, note: ids.get(s.note) ?? s.note })) };
}

export async function load(madeUp: boolean): Promise<{ data: Data; real: boolean }> {
  const r = await fetch("/real.local.json").catch(() => null), real: Data | null = r?.ok && r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!real) return { data: standIn(), real: false };
  return { data: madeUp ? renamed(real) : real, real: !madeUp };
}
