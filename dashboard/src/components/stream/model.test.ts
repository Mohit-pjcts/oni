import { describe, expect, it } from "vitest";
import { initialState, needsQuote, reduce } from "./model";
import { openTabs, type TabSpace } from "./SpaceTabs";
import { trustFor } from "@/lib/stream";
import { staleSpaces } from "./Offers";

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
    event("reply", { content: "answer", reply_id: 3, engine: "codex" });
    expect(state.messages.find((m) => m.id === 3)?.engine).toBe("codex");  // "Answered by Codex" at once, not after a reload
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
    expect(openTabs(tabs, { opened: {}, pinned: ["pinned", "archived"], closed: { closed: 4999, recent: 4999 } }, 5001))
      .toEqual(["recent", "busy", "queued", "pinned"]);
  });

  it("offers trust for an identified source", () => {
    expect(trustFor("fetch_web read https://Example.org/doc, which is not a trusted site")).toEqual({ kind: "site", value: "example.org" });
    expect(trustFor("read messages from +12345678")).toEqual({ kind: "sender", value: "+12345678" });
    expect(trustFor("read messages from an unknown sender")).toBeNull();
    expect(trustFor("WebSearch returned raw web content")).toBeNull();
  });
});

describe("reopen offers", () => {
  it("collects one offer per archived Space and clears it on dismissal", () => {
    let s = initialState();
    const ev = (id: number, space: string) => ({ type: "suggest_reopen", space: "none", message_id: id, data: { space }, ts: 1 });
    s = reduce(s, { type: "event", event: ev(7, "Lisbon Trip") });
    s = reduce(s, { type: "event", event: ev(8, "Lisbon Trip") });
    expect(s.reopens).toEqual([{ messageId: 7, space: "Lisbon Trip" }]);
    expect(reduce(s, { type: "dismissReopen", messageId: 7 }).reopens).toEqual([]);
  });
});

describe("archive offers", () => {
  const day = 86400, now = 1_800_000_000;
  const sp = (id: string, status: string, ago: number | null) => ({ id, status, last_at: ago === null ? null : now - ago * day });
  it("offers only active Spaces idle for over 30 days, and not again right after Keep", () => {
    const spaces = [sp("Old", "active", 45), sp("Fresh", "active", 3), sp("Gone", "archived", 90), sp("Never", "active", null), sp("Kept", "active", 60)];
    expect(staleSpaces(spaces, {}, now)).toEqual([{ id: "Old", days: 45 }, { id: "Kept", days: 60 }]);
    expect(staleSpaces(spaces, { Kept: now - 5 * day }, now).map((s) => s.id)).toEqual(["Old"]);
    expect(staleSpaces(spaces, { Kept: now - 40 * day }, now).map((s) => s.id)).toEqual(["Old", "Kept"]);
  });
});
