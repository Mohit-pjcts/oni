import { describe, expect, it } from "vitest";
import { initialState, needsQuote, reduce } from "./model";
import { openTabs, type TabSpace } from "./SpaceTabs";
import { trustFor } from "@/lib/stream";

describe("Stream", () => {
  it("tracks one exchange through its tool, approval, interleaved reply and re-file", () => {
    let state = initialState();
    const event = (type: string, data: Record<string, unknown>, message_id = 1, space = "Math") => {
      state = reduce(state, { type: "event", event: { type, data, message_id, space, ts: 100 } });
    };
    event("message", { content: "question", position: 0 });
    event("running", { turn_id: "t" });
    event("turn.tool_use", { id: "a", name: "Read", input: { path: "draft" } });
    event("turn.approval_request", { id: "gate", tool: "Read" });
    expect(state.approvals[0].message_id).toBe(1);
    event("turn.approval_resolved", { id: "gate" });
    event("turn.tool_result", { id: "a", ok: true, preview: "ok" });
    expect(state.live[1].steps[0]).toMatchObject({ name: "Read", status: "ok", preview: "ok" });
    event("message", { content: "another question", position: 1 }, 2);
    event("reply", { content: "answer", reply_id: 3 });
    expect(needsQuote(state.messages, 2)?.id).toBe(1);
    expect(state.live[1]).toMatchObject({ status: "done", turnId: "t" });
    expect(state.live[2].status).toBe("queued");
    expect(state.approvals).toEqual([]);
    event("refiled", {}, 1, "Writing");
    expect(state.messages.map(m => m.space)).toEqual(["Writing", "Math", "Writing"]);
    const older = { ...state.messages[0], id: 0 };
    const page = { messages: [older, state.messages[0]], queued: {}, running: {}, approvals: [] };
    state = reduce(state, { type: "page", page, older: true, limit: 40 });
    expect(state.messages.map(m => m.id)).toEqual([0, 1, 2, 3]);
    expect(state.hasMore).toBe(false);
  });

  it("opens pinned and active tabs and respects close time and archive", () => {
    const row = (id: string, props: Partial<TabSpace> = {}): TabSpace => ({
      id, queued: 0, running: false, tainted: [], status: "active", last_at: null, ...props,
    });
    const tabs = [row("old", { last_at: 100 }), row("recent", { last_at: 5000 }),
      row("busy", { running: true }), row("queued", { queued: 1 }), row("pinned"),
      row("closed", { last_at: 4990 }), row("archived", { status: "archived" })];
    expect(openTabs(tabs, { pinned: ["pinned", "archived"], closed: { closed: 4999, recent: 4999 } }, 5001))
      .toEqual(["recent", "busy", "queued", "pinned"]);
  });

  it("offers trust for an identified source", () => {
    expect(trustFor("fetch_web read https://Example.org/doc, which is not a trusted site")).toEqual({ kind: "site", value: "example.org" });
    expect(trustFor("read messages from +12345678")).toEqual({ kind: "sender", value: "+12345678" });
    expect(trustFor("read messages from an unknown sender")).toBeNull();
    expect(trustFor("WebSearch returned raw web content")).toBeNull();
  });
});
