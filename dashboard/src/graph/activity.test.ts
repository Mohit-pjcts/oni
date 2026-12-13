import { describe, expect, it } from "vitest";
import type { AgentGraphData, OniEvent } from "../api";
import { AgentTracker, BUILTIN_HUB, vaultActions } from "./activity";

const ev = (type: OniEvent["type"], data: Record<string, any> = {}): OniEvent => ({ type, data, ts: 1 });

const graph: AgentGraphData = {
  nodes: [
    { id: "oni", kind: "supervisor", label: "Oni", group: "oni" },
    { id: "box:builtin", kind: "toolbox", label: "built-in", group: "builtin" },
    { id: "Bash", kind: "tool", label: "Bash", group: "builtin" },
    { id: "box:vault", kind: "toolbox", label: "vault", group: "vault" },
    { id: "mcp__oni__search_vault", kind: "tool", label: "search_vault", group: "vault" },
    { id: "researcher", kind: "subagent", label: "researcher", group: "researcher" },
    { id: "researcher:WebSearch", kind: "tool", label: "WebSearch", group: "researcher", tool_name: "WebSearch" },
  ],
  links: [],
};

describe("vaultActions", () => {
  const idx = new Map([["A.md", 0], ["B.md", 1]]);
  it("maps known paths and drops unknown ones", () => {
    expect(vaultActions(ev("vault_touch", { kind: "search", paths: ["A.md", "ghost.md", "B.md"] }), idx)).toEqual({ kind: "search", nodes: [0, 1] });
    expect(vaultActions(ev("vault_touch", { kind: "read", paths: ["ghost.md"] }), idx)).toBeNull();
    expect(vaultActions(ev("vault_touch", { kind: "weird", paths: ["A.md"] }), idx)).toBeNull();
    expect(vaultActions(ev("tool_use", {}), idx)).toBeNull();
  });
});

describe("AgentTracker", () => {
  it("routes a main-agent tool through its toolbox hub and ends it on the result", () => {
    const t = new AgentTracker(graph);
    expect(t.handle(ev("tool_use", { id: "1", name: "mcp__oni__search_vault", agent: null }))).toEqual([
      { type: "start", callId: "1", nodeId: "mcp__oni__search_vault", path: ["oni", "box:vault", "mcp__oni__search_vault"], sustain: true }]);
    expect(t.handle(ev("tool_result", { id: "1", ok: false }))).toEqual([{ type: "end", callId: "1", nodeId: "mcp__oni__search_vault", ok: false }]);
    expect(t.handle(ev("tool_result", { id: "1", ok: true }))).toEqual([]);  // a result is only reported once
  });

  it("attributes a subagent's inner calls to the subagent, not to Oni", () => {
    const t = new AgentTracker(graph);
    const spawn = t.handle(ev("tool_use", { id: "T1", name: "Task", agent: null, subagent: "researcher" }));
    expect(spawn).toEqual([{ type: "start", callId: "T1", nodeId: "researcher", path: ["oni", "researcher"], sustain: true }]);
    const inner = t.handle(ev("tool_use", { id: "W1", name: "WebSearch", agent: "T1" }));
    expect(inner).toEqual([{ type: "start", callId: "W1", nodeId: "researcher:WebSearch", path: ["researcher", "researcher:WebSearch"], sustain: true }]);
    expect(t.handle(ev("tool_result", { id: "T1", ok: true }))[0]).toMatchObject({ type: "end", nodeId: "researcher" });
  });

  it("lights the built-in hub for a tool the graph does not list", () => {
    const t = new AgentTracker(graph);
    const [a] = t.handle(ev("tool_use", { id: "x", name: "TodoWrite", agent: null }));
    expect(a).toMatchObject({ type: "start", nodeId: BUILTIN_HUB, path: ["oni", BUILTIN_HUB] });
  });

  it("tracks turn and approval state", () => {
    const t = new AgentTracker(graph);
    expect(t.handle(ev("turn_started"))).toEqual([{ type: "turn", on: true }]);
    expect(t.handle(ev("approval_request", { id: "a" }))).toEqual([{ type: "approval", on: true }]);
    expect(t.handle(ev("approval_resolved", { id: "a", approved: true }))).toEqual([{ type: "approval", on: false }]);
    expect(t.handle(ev("result", { ok: true }))).toEqual([{ type: "turn", on: false }]);
    expect(t.handle(ev("error", {}))).toEqual([{ type: "turn", on: false }]);
  });
});
