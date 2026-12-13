import { describe, expect, it } from "vitest";
import type { EventType, OniEvent } from "./api";
import { addUser, applyEvent, emptyView, fromHistory, pendingApprovals } from "./timeline";

const ev = (type: EventType, data: Record<string, any> = {}, ts = 1): OniEvent => ({ type, data, ts });
const run = (events: OniEvent[], start = emptyView()) => events.reduce(applyEvent, start);

describe("timeline", () => {
  it("builds a normal answer and does not duplicate the result text", () => {
    const v = run([ev("turn_started"), ev("text", { text: "Hello", agent: null }), ev("result", { text: "Hello", is_error: false, cost_usd: 0.01 })]);
    expect(v.items.map((i) => i.kind)).toEqual(["assistant"]);
    expect(v.running).toBe(false);
    expect(v.costUsd).toBe(0.01);
  });
  it("falls back to the result text when no text event arrived", () => {
    const v = run([ev("turn_started"), ev("result", { text: "Only in result", is_error: false })]);
    expect(v.items).toMatchObject([{ kind: "assistant", text: "Only in result" }]);
  });
  it("hides subagent text but shows its tool calls", () => {
    const v = run([
      ev("turn_started"),
      ev("text", { text: "researcher chatter", agent: "toolu_9" }),
      ev("tool_use", { id: "a", name: "WebFetch", input: { url: "x" }, agent: "toolu_9" }),
    ]);
    expect(v.items).toHaveLength(1);
    expect(v.items[0]).toMatchObject({ kind: "tool", agent: "toolu_9", status: "running" });
  });
  it("matches tool results by id and marks failures", () => {
    const v = run([ev("tool_use", { id: "a", name: "X", input: {} }), ev("tool_use", { id: "b", name: "Y", input: {} }), ev("tool_result", { id: "b", ok: false, preview: "boom" })]);
    expect(v.items.map((i) => (i.kind === "tool" ? i.status : ""))).toEqual(["running", "error"]);
  });
  it("tracks approvals through request and resolution", () => {
    let v = run([ev("approval_request", { id: "ap1", tool: "mcp__oni__send_email", input: { to: "a" }, reason: "sends" })]);
    expect(pendingApprovals(v)).toHaveLength(1);
    v = applyEvent(v, ev("approval_resolved", { id: "ap1", approved: false }));
    expect(pendingApprovals(v)).toHaveLength(0);
    expect(v.items[0]).toMatchObject({ status: "declined" });
  });
  it("taint sets the flag and a new turn clears it", () => {
    let v = run([ev("turn_started"), ev("taint", { tool: "Bash", reason: "fetched data" })]);
    expect(v.tainted).toBe(true);
    v = applyEvent(v, ev("turn_started"));
    expect(v.tainted).toBe(false);
  });
  it("shows an engine switch and keeps the turn running", () => {
    const v = run([ev("turn_started"), ev("engine_switch", { from: "claude", to: "codex", reason: "usage limit reached" }), ev("text", { text: "hi", agent: null })]);
    expect(v.running).toBe(true);
    expect(v.items.map((i) => i.kind)).toEqual(["switch", "assistant"]);
  });
  it("an error stops the turn and shows the message", () => {
    const v = run([ev("turn_started"), ev("error", { message: "rate limited" })]);
    expect(v.running).toBe(false);
    expect(v.items[0]).toMatchObject({ kind: "error", message: "rate limited" });
  });
  it("loads history and appends the user's message", () => {
    const v = addUser(fromHistory([{ id: 1, role: "user", content: "hi", created_at: 0 }, { id: 2, role: "assistant", content: "hello", created_at: 0 }]), "next");
    expect(v.items.map((i) => (i.kind === "user" || i.kind === "assistant" ? i.text : ""))).toEqual(["hi", "hello", "next"]);
  });
});
