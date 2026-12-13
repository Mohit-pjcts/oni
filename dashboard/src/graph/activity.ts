// Turns the live event feed into things the two graphs should do. Pure: no DOM, no Pixi, so the routing is unit-testable.
import type { AgentGraphData, OniEvent, VaultGraphData } from "../api";

// ---- Vault: which notes light up -------------------------------------------------------------------

export type VaultAction = { kind: "search" | "read" | "write"; nodes: number[] };

export function vaultActions(e: OniEvent, indexById: Map<string, number>): VaultAction | null {
  if (e.type !== "vault_touch") return null;
  const kind = e.data.kind as VaultAction["kind"];
  const nodes = ((e.data.paths as string[] | undefined) ?? []).map((p) => indexById.get(p)).filter((i): i is number => i !== undefined);
  return nodes.length && (kind === "search" || kind === "read" || kind === "write") ? { kind, nodes } : null;
}

export const vaultIndex = (g: VaultGraphData) => new Map(g.nodes.map((n, i) => [n.id, i]));

// ---- Agents: which agent / tool is working ---------------------------------------------------------

export type AgentAction =
  | { type: "turn"; on: boolean }
  | { type: "approval"; on: boolean }
  | { type: "start"; callId: string; nodeId: string; path: string[]; sustain: boolean }
  | { type: "end"; callId: string; nodeId: string; ok: boolean };

const SPAWN_TOOLS = new Set(["Task", "Agent"]);
export const BUILTIN_HUB = "box:builtin";

/** Follows tool calls across the supervisor and its subagents. A subagent's events carry the id of the call that spawned
 *  it (as `agent`), and the spawn call's input names it (as `subagent`), so one map attributes every inner call. */
export class AgentTracker {
  private owners = new Map<string, string>();  // spawn call id -> subagent node id
  private calls = new Map<string, { nodeId: string; spawn: boolean }>();
  private hubOf = new Map<string, string>();
  private ids = new Set<string>();

  constructor(graph: AgentGraphData) {
    this.ids = new Set(graph.nodes.map((n) => n.id));
    for (const n of graph.nodes) if (n.kind === "tool") this.hubOf.set(n.id, n.group === "builtin" ? BUILTIN_HUB : this.ids.has(n.group) ? n.group : `box:${n.group}`);
  }

  handle(e: OniEvent): AgentAction[] {
    const d = e.data;
    switch (e.type) {
      case "turn_started": return [{ type: "turn", on: true }];
      case "result": case "error": return [{ type: "turn", on: false }];
      case "approval_request": return [{ type: "approval", on: true }];
      case "approval_resolved": return [{ type: "approval", on: false }];
      case "tool_use": return this.toolUse(d.id, d.name, d.agent ?? null, d.subagent ?? null);
      case "tool_result": {
        const call = this.calls.get(d.id);
        if (!call) return [];
        this.calls.delete(d.id);
        return [{ type: "end", callId: d.id, nodeId: call.nodeId, ok: d.ok !== false }];
      }
      default: return [];
    }
  }

  private toolUse(id: string, name: string, agent: string | null, subagent: string | null): AgentAction[] {
    if (SPAWN_TOOLS.has(name) && subagent && this.ids.has(subagent)) {
      this.owners.set(id, subagent);
      this.calls.set(id, { nodeId: subagent, spawn: true });
      return [{ type: "start", callId: id, nodeId: subagent, path: ["oni", subagent], sustain: true }];
    }
    const owner = agent ? this.owners.get(agent) : undefined;
    let nodeId = owner && this.ids.has(`${owner}:${name}`) ? `${owner}:${name}` : name;
    if (!this.ids.has(nodeId)) nodeId = BUILTIN_HUB;  // a tool the graph doesn't list (Todo, ToolSearch…): light the built-in hub
    const hub = this.hubOf.get(nodeId);
    const path = owner && nodeId.startsWith(`${owner}:`) ? [owner, nodeId] : owner ? [owner] : hub && hub !== nodeId ? ["oni", hub, nodeId] : ["oni", nodeId];
    this.calls.set(id, { nodeId, spawn: false });
    return [{ type: "start", callId: id, nodeId, path, sustain: true }];
  }
}
