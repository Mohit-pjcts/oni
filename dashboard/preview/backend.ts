// A backend that lives in the page: it answers every request itself, so the preview cannot reach the real Oni even by accident.
// Three made-up messages go through the real chat as live events.
import type { StreamMessage } from "@/lib/stream";
import type { Data } from "./data";

type Out = (o: unknown) => void;
interface Did { name: string; input: Record<string, unknown>; out: string; ms: number; gap?: number }
export type Story = "slow" | "burst" | "asking";
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms)), json = (v: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(v), { status, headers: { "content-type": "application/json" } });

export function pretend(d: Data) {
  const nodes = d.vault.nodes, folder = (id: string) => id.split("/").slice(0, -1).join("/"), homes = d.spaces.map((s) => ({ ...s, dir: folder(s.note) }));
  const of = (k: number) => { const h = homes[k % homes.length]; return nodes.filter((n) => n.id.startsWith(`${h?.dir}/`)).sort((a, b) => b.degree - a.degree); };
  const big = homes.map((h, i) => ({ id: h.id, own: of(i) })).filter((x) => x.own.length > 7).sort((a, b) => b.own.length - a.own.length), one = big[2] ?? big[0], two = big[4] ?? big[0], three = big[1] ?? big[0];
  const read = (n: { id: string; title: string }, ms: number, gap = 250): Did => ({ name: "mcp__oni__read_vault_note", input: { note: n.id }, out: `[${n.id}]\n…`, ms, gap }), title = (n: { title: string }) => n.title;
  const stories: Record<Story, { text: string; space: string; did: Did[]; answer: string }> = {
    slow: {
      text: `What did we decide about ${one.id}, and what is still open?`, space: one.id,
      did: [
        { name: "mcp__oni__search_vault", input: { query: "open decisions" }, out: one.own.slice(1, 6).map((n) => `- ${n.id}: …`).join("\n"), ms: 2400 }, read(one.own[1], 3000), read(one.own[4], 2800),
        { name: "mcp__oni__google_calendar_events", input: {}, out: "Tue 10:00 Site visit\nThu 15:30 Review", ms: 2600 }, { name: "mcp__oni__vault_writeback", input: { note: one.own[0].id }, out: `[${one.own[0].id}]\nRecorded`, ms: 2200 },
      ],
      answer: `Two things are settled and one is open.\n\n- **Settled:** the first version stays small, and the review is on Thursday at 15:30.\n- **Settled:** costs are split evenly until spring.\n- **Open:** who writes the summary. It was raised twice and nobody took it.\n\nI added this to **${title(one.own[0])}**, so it is there for the next session.`,
    },
    burst: {
      text: "Get everything ready for tomorrow morning", space: two.id,
      did: [
        { name: "mcp__oni__schedule_list", input: {}, out: "09:00 Seminar\n11:00 Call\n14:00 Studio", ms: 420 }, { name: "mcp__oni__list_board_tasks", input: {}, out: "- a\n- b\n- c\n- d", ms: 360 }, read(two.own[1], 480, 120), read(three.own[2], 420, 90), read(three.own[6], 520, 90),
        { name: "mcp__oni__search_emails", input: { query: "tomorrow" }, out: "3 results", ms: 700, gap: 80 }, { name: "Bash", input: { description: "collect the slides" }, out: "done", ms: 520, gap: 80 }, { name: "mcp__oni__reminders_list", input: {}, out: "- Bring the charger", ms: 460, gap: 90 },
        { name: "WebSearch", input: { query: "ferry times" }, out: "…", ms: 900, gap: 90 }, { name: "mcp__oni__write_vault_note", input: { title: two.own[0].id }, out: `[${two.own[0].id}]`, ms: 640, gap: 90 },
      ],
      answer: "Tomorrow is ready.\n\n| Time | What | To bring |\n|---|---|---|\n| 09:00 | Seminar | The reading, printed |\n| 11:00 | Call | Two questions from the board |\n| 14:00 | Studio | Charger |\n\nThe 08:10 ferry gets you there with ten minutes to spare.",
    },
    asking: {
      text: "Tell Sam the review moves to Thursday", space: three.id,
      did: [read(three.own[1], 1500), { name: "mcp__oni__contacts_search", input: { query: "Sam" }, out: "Sam Example|work:+000000000", ms: 1200 }, { name: "mcp__oni__google_calendar_freebusy", input: {}, out: "Free Thursday 15:00 to 17:00", ms: 1700 }],
      answer: "Sent. The review is on Thursday at 15:30 now, and I moved it in your calendar too.",
    },
  };

  let id = 40, out: Out | null = null; const answers = new Map<string, (yes: boolean) => void>(), turns = new Map<string, unknown>(), now = () => Date.now() / 1000;
  const messages: StreamMessage[] = []; let asking: unknown[] = [];
  const say = (type: string, space: string | null, message_id: number | null, data: Record<string, unknown> = {}) => out?.({ type, space, message_id, data, ts: now() });
  const keep = (m: Partial<StreamMessage> & Pick<StreamMessage, "id" | "role" | "content" | "space">) => messages.push({ thread_id: "p", engine: null, created_at: now(), channel: "dashboard", turn_id: null, reply_to: null, ...m });

  async function play(s: Story, text = stories[s].text): Promise<void> {
    const story = stories[s], me = ++id, turn = `turn-${me}`, sp = story.space; let k = 0;
    keep({ id: me, role: "user", content: text, space: sp }); say("message", sp, me, { content: text, channel: "dashboard" }); await wait(260); say("running", sp, me, { turn_id: turn });
    const step = async (x: Did, before?: () => Promise<boolean>) => { await wait(x.gap ?? 300); const t = `${turn}-${++k}`; say("turn.tool_use", sp, me, { id: t, name: x.name, input: x.input }); const ok = before ? await before() : (await wait(x.ms), true); say("turn.tool_result", sp, me, { id: t, ok, preview: ok ? x.out : "Error: the user declined this action" }); return ok; };
    for (const x of story.did) await step(x);
    let answer = story.answer;
    if (s === "asking") {
      const a = { id: `ask-${me}`, tool: "mcp__oni__send_email", input: { to: "sam@example.com", subject: "Review on Thursday", body: "Hi Sam,\n\nThe review moves to Thursday at 15:30, same room. Does that still work for you?\n\nBest" }, reason: "send_email sends something to another person", space: sp, taint_only: false, message_id: me };
      const yes = await step({ name: a.tool, input: a.input, out: "Sent", ms: 0 }, () => new Promise((r) => { asking = [a]; answers.set(a.id, (y) => { asking = []; say("turn.approval_resolved", sp, me, { id: a.id }); live({ type: "approval_resolved", id: a.id }); r(y); }); say("turn.approval_request", sp, me, a); live({ type: "approval_request", ...a }); }));
      if (!yes) answer = "All right, I didn't send it. The draft is above if you want to change it.";
    }
    await wait(350);
    for (const part of answer.match(/[\s\S]{1,14}/g)!) { say("turn.delta", sp, me, { text: part }); await wait(16); }
    say("turn.text", sp, me, { text: answer }); say("turn.result", sp, me, {}); keep({ id: ++id, role: "assistant", content: answer, space: sp, reply_to: me, turn_id: turn, engine: "claude" });
    say("reply", sp, me, { reply_id: id, content: answer, engine: "claude" }); turns.set(turn, { index: 0, user: { content: text }, reply: answer, events: story.did.map((x, i) => ({ kind: "tool", id: `${turn}-${i + 1}`, agent: "oni", name: x.name, input: x.input, output: x.out, status: "ok" })) });
  }

  let liveOut: Out | null = null; const live = ({ type, ...data }: Record<string, unknown>) => liveOut?.({ type, data });
  const feed = (take: (o: Out) => void, signal?: AbortSignal | null) => new Response(new ReadableStream({ start(c) { const e = new TextEncoder(); take((o) => { try { c.enqueue(e.encode(`event: ${(o as { type: string }).type}\ndata: ${JSON.stringify(o)}\n\n`)); } catch { /* closed */ } }); c.enqueue(e.encode(": here\n\n")); signal?.addEventListener("abort", () => { try { c.close(); } catch { /* closed already */ } }); } }), { headers: { "content-type": "text/event-stream" } });
  // One finished message is there from the start, so the page does not open empty.
  { const did = stories.slow.did.slice(1, 3); keep({ id: 11, role: "user", content: `Which notes about ${two.id} should I read first?`, space: two.id, created_at: now() - 1500 }); keep({ id: 12, role: "assistant", content: `Start with **${title(two.own[0])}**: it links to nearly everything else. Then **${title(two.own[1])}**, which has the newest decisions. The rest can wait until you need it.`, space: two.id, reply_to: 11, turn_id: "turn-11", engine: "claude", created_at: now() - 1480 });
    turns.set("turn-11", { index: 0, user: { content: "" }, reply: "", events: [read(two.own[0], 1), read(two.own[1], 1), did[0]].map((x, i) => ({ kind: "tool", id: `turn-11-${i}`, agent: "oni", name: x.name, input: x.input, output: x.out, status: "ok" })) }); }

  window.fetch = async (input, init) => {
    const url = new URL(typeof input === "string" ? input : input instanceof URL ? input.href : input.url, location.href), path = url.pathname, method = init?.method ?? "GET", body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    if (path === "/vault/graph") return json(d.vault);
    if (path === "/agents/graph") return json(d.agents);
    if (path === "/health") return json({ status: "ok", engine: "claude", active_turns: [], usage: { five_hour: 0.31, seven_day: 0.12, status: "allowed", resets_at: null }, defer_background: false, defer_housekeeping: false, outage: null, answering: "claude", claude_blocked: null, codex: { available: true, ready: true, back_at: null } });
    if (path === "/spaces") return json({ spaces: homes.map((h) => ({ id: h.id, aliases: [], description: "", files: "", output_dir: "", status: "active", note: h.note, working_log: "", running: false, queued: 0, tainted: [], session: null, context_tokens: 0, last_at: [one.id, two.id, three.id].includes(h.id) ? now() - 300 : null, examples: 0, recent: false })), none: { running: false, queued: 0, tainted: [], session: null, context_tokens: 0, last_at: null } });
    if (path === "/stream/events") return feed((send) => { out = (e) => send({ type: "stream", data: e }); out({ type: "hello", space: null, message_id: null, data: {}, ts: now() }); }, init?.signal);
    if (path === "/live") return feed((o) => { liveOut = o; }, init?.signal);
    if (path.startsWith("/stream/turn/")) return json(turns.get(path.split("/").pop()!) ?? { index: 0, user: null, events: [], reply: null });
    if (path === "/stream" && method === "POST") { void play("slow", body.text); return json({ message_id: id, space: stories.slow.space, route: "keyword", score: 1, position: 0, suggest: null }); }
    if (path === "/stream") { const s = url.searchParams.get("space"); return json({ messages: messages.filter((m) => !s || m.space === s), queued: {}, running: {}, approvals: asking }); }
    if (path.startsWith("/approvals/")) { answers.get(path.split("/").pop()!)?.(!!body.approved); return json({ resolved: true }); }
    if (path === "/approvals") return json(asking);
    if (path === "/model") return json({ model: "claude-sonnet-5-6", effort: "medium", models: [{ id: "claude-sonnet-5-6", name: "Sonnet 5.6" }, { id: "claude-opus-5-6", name: "Opus 5.6" }], efforts: ["low", "medium", "high"] });
    return path.startsWith("/stream/warm") ? json({ warm: true }) : json({ detail: "This page is only a preview: nothing here reaches Oni." }, 404);
  };
  return { play };
}
