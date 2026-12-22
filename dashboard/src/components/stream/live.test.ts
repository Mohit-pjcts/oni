import { describe, expect, it } from "vitest";
import type { StreamEvent, StreamMessage, StreamPage } from "@/lib/stream";
import { initialState, preview, reduce, STOPPED, switched, type Action, type StreamState } from "./model";
import { about } from "./say";
import { likelySpace } from "./StreamPanel";
import { howManyFit, openTabs, type TabSpace } from "./SpaceTabs";

const run = (state: StreamState, ...actions: Action[]) => actions.reduce(reduce, state);
const event = (type: string, data: Record<string, unknown> = {}, message_id = 1, space = "Harbour"): Action => ({ type: "event", event: { type, data, message_id, space, ts: 100 } as StreamEvent });
const message = (id: number, extra: Partial<StreamMessage> = {}): StreamMessage => ({ id, thread_id: "", role: "user", content: `m${id}`, engine: null, created_at: id, channel: null, turn_id: null, reply_to: null, space: "Harbour", ...extra });
const page = (messages: StreamMessage[], extra: Partial<StreamPage> = {}): Action => ({ type: "page", older: false, limit: 40, page: { messages, queued: {}, running: {}, approvals: [], ...extra } });
const texts = (s: StreamState, id = 1) => s.live[id].steps.map((x) => (x.kind === "tool" ? x.name : x.text));
const item = { key: "k", text: "slack water?", space: null, files: [], at: 50, error: null };

describe("an answer arriving word by word", () => {
  const begun = run(initialState(), event("message", { content: "q" }), event("running", { turn_id: "t" }));

  it("grows one block, which the whole text then replaces", () => {
    const growing = run(begun, event("turn.delta", { text: "High wa" }), event("turn.delta", { text: "ter at" }));
    expect(growing.live[1].steps).toEqual([{ kind: "text", text: "High water at", agent: null, writing: true }]);
    const whole = run(growing, event("turn.text", { text: "High water at 07:11." }));
    expect(whole.live[1].steps).toEqual([{ kind: "text", text: "High water at 07:11.", agent: null }]);
    expect(texts(run(whole, event("turn.delta", { text: "And" })))).toEqual(["High water at 07:11.", "And"]);
  });

  it("holds the words back after joining half way through a sentence, until a block is whole", () => {
    const joined = run(initialState(), page([message(1)], { queued: { Harbour: [{ message_id: 1, text: "q", running: true }] }, running: { Harbour: { message_id: 1, turn_id: "t" } } }), event("turn.delta", { text: "ter at" }));
    expect(joined.live[1].steps).toEqual([]);
    expect(texts(run(joined, event("turn.text", { text: "High water at 07:11." }), event("turn.delta", { text: "Low" })))).toEqual(["High water at 07:11.", "Low"]);
  });

  it("keeps a helper's words out of the answer", () => {
    expect(run(begun, event("turn.delta", { text: "inner", agent: "researcher" })).live[1].steps).toEqual([]);
  });

  it("says what Oni has started on until there is something to show", () => {
    const s = run(begun, event("turn.doing", { what: "tool", tool: "Read" }));
    expect(about(s.live[1].doing!)).toBe("Reading");
    expect(run(s, event("turn.tool_use", { id: "a", name: "Read" })).live[1].doing).toBeNull();
  });

  it("stops writing when the turn is stopped, and says who stopped it", () => {
    const s = run(begun, event("turn.delta", { text: "High wa" }), event("turn.error", { kind: "cancelled" }));
    expect(s.live[1].steps.some((x) => x.kind === "text" && x.writing)).toBe(false);
    expect(texts(s)).toContain(STOPPED);
  });

  it("puts what happened before a reload in front of what has happened since, once", () => {
    const tool = (id: string, status: "ok" | "pending") => ({ kind: "tool" as const, id, name: id, input: {}, agent: null, status, preview: null });
    const s = run(begun, event("turn.tool_use", { id: "b", name: "b" }), event("turn.tool_result", { id: "b", ok: true }), event("turn.tool_use", { id: "c", name: "c" }),
      { type: "catchUp", messageId: 1, steps: [tool("a", "ok"), tool("b", "pending")] });
    expect(texts(s)).toEqual(["a", "b", "c"]);
    expect(s.live[1].steps[1]).toMatchObject({ status: "ok" });
  });

  it("says in words why Codex took over", () => {
    expect(switched("codex", "Claude login expired")).toBe("Codex took this over, because Claude's login has expired.");
    expect(switched("codex", "usage limit reached")).toBe("Codex took this over, because Claude's usage limit is reached for now.");
    expect(switched("claude", "")).toBe("Claude is back and took this over.");
  });
});

describe("a message you send", () => {
  it("is replaced by the real one, whichever of the two answers comes first", () => {
    const sending = run(initialState(), { type: "sending", item });
    const byEvent = run(sending, event("message", { content: item.text }, 7), { type: "sent", key: "k", messageId: 7, space: "Harbour", now: 51 });
    const byReply = run(sending, { type: "sent", key: "k", messageId: 7, space: "Harbour", now: 51 }, event("message", { content: item.text }, 7));
    for (const s of [byEvent, byReply]) { expect(s.outbox).toEqual([]); expect(s.messages.map((m) => m.id)).toEqual([7]); }
  });

  it("stays, with the reason, when it did not arrive, also in another Space", () => {
    const s = run(initialState(), { type: "sending", item }, { type: "unsent", key: "k", error: "no answer" }, { type: "filter", filter: { space: "Kelpie", q: null, since: null } });
    expect(s.outbox).toEqual([{ ...item, error: "no answer" }]);
  });

  it("is not offered again when Oni turns out to have it", () => {
    const s = run(initialState(), { type: "sending", item: { ...item, error: "closed" } });
    expect(run(s, page([message(3, { content: item.text, created_at: 50.4 })])).outbox).toEqual([]);
    expect(run(s, page([message(3, { content: item.text, created_at: 10 })])).outbox).toHaveLength(1);  // the same words, earlier
  });
});

describe("reading back", () => {
  it("keeps what you scrolled back to when the newest page is read again", () => {
    const s = run(initialState(), page([message(5), message(6)]), { type: "page", older: true, limit: 2, page: { messages: [message(1), message(2)], queued: {}, running: {}, approvals: [] } }, page([message(6), message(7)]));
    expect(s.messages.map((m) => m.id)).toEqual([1, 2, 5, 6, 7]);
  });

  it("shows a Space from what is here already, but never guesses a search", () => {
    const all = [message(1), message(2, { space: "Kelpie" })];
    expect(preview(all, { space: "Kelpie", q: null, since: null }).map((m) => m.id)).toEqual([2]);
    expect(preview(all, { space: null, q: "x", since: null })).toEqual([]);
  });
});

describe("Space tabs", () => {
  it("fold what does not fit, leaving room for the button that holds the rest", () => {
    expect(howManyFit([50, 80, 80], 230, 10, 60)).toBe(3);
    expect(howManyFit([50, 80, 80], 229, 10, 60)).toBe(2);
    expect(howManyFit([50, 80, 80], 40, 10, 60)).toBe(0);
  });

  it("stay for an hour after you looked at one, unless you close it", () => {
    const row: TabSpace = { id: "Kelpie", queued: 0, running: false, tainted: [], status: "active", last_at: 10 };
    const saved = { pinned: [], closed: {}, opened: { Kelpie: 9000 } };
    expect(openTabs([row], saved, 9100)).toEqual(["Kelpie"]);
    expect(openTabs([row], { ...saved, closed: { Kelpie: 9050 } }, 9100)).toEqual([]);
    expect(openTabs([row], saved, 9000 + 3601)).toEqual([]);
  });
});

it("gets the Space ready where the next message will most likely go", () => {
  const said = [message(1, { created_at: 1000, space: "Harbour" }), message(2, { created_at: 1010, role: "assistant", space: "Pottery" })];
  expect(likelySpace(said, 1500)).toBe("Harbour");
  expect(likelySpace(said, 1700)).toBe("none");  // Oni no longer assumes you go on with it
  expect(likelySpace([], 1500)).toBe("none");
});
