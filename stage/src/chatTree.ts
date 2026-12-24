// Parse a single AX snapshot. Only structured rows and message controls establish
// boundaries. A mention, name or "You:" in the body never selects a conversation.
import { createHash } from "node:crypto";
import type { AxElement, Observation } from "./contracts.ts";
import { inWebPage, windowElements } from "./perceive.ts";

export type ChatApp = "instagram" | "whatsapp" | "imessage";
export type Code = "no_app" | "not_signed_in" | "wrong_account" | "no_chat" | "ambiguous" | "unreadable" | "busy" | "locked" | "text_in_box" | "stopped" | "error";
export class ChatError extends Error {
  constructor(readonly code: Code) { super(code); }
}
export function fail(code: Code): never { throw new ChatError(code); }
export const hash = (...parts: unknown[]) => createHash("sha256").update(JSON.stringify(parts)).digest("hex");
/** NFKC: a name in decorative letters ("𝖆𝖓𝖌𝖆𝖉") is the same name */
export const key = (s: string) => s.trim().normalize("NFKC").toLowerCase();
const accountKey = (s: string) => key(s).replace(/^@/, "");
const label = (e: AxElement) => (e.label || e.value || "").replace(/[\u200e\u200f]/g, "").trim();
const composer = /^(?:(?:type|write|send|compose) (?:a )?)?(?:imessage|text message|message)(?:\.{3}|…)?$/i;
export const isComposer = (e: AxElement) => !!e.token && /^AXText(?:Area|Field)$/.test(e.role) && composer.test(e.label?.trim() ?? "");
export const placeholderText = (text: string) => composer.test(text.trim()) && /(?:…|\.{3})$/.test(text.trim());

// The driver omits many static labels from elements but includes them in the
// indented markdown tree. Keep their containing row and order, including repeats.
type Node = { el: AxElement; children: Node[] };
function tree(obs: Observation, els: AxElement[]): Node[] {
  const nodes = new Map(els.map(el => [el.index, { el, children: [] } as Node]));
  const roots: Node[] = [];
  for (const node of nodes.values()) {
    (nodes.get(node.el.parent!)?.children ?? roots).push(node);
  }
  const stack: { indent: number; node: Node }[] = [];
  for (const line of obs.markdown?.split("\n") ?? []) {
    const m = /^(\s*)- (?:\[(\d+)\] )?(AX\w+)\b(?: \((.*?)\))?(?: = "(.*)")?/.exec(line);
    if (!m) continue;
    const indent = m[1].length;
    while (stack.length && stack.at(-1)!.indent >= indent) stack.pop();
    const node = nodes.get(Number(m[2]));
    if (node) stack.push({ indent, node });
    else if (stack.length && /^AX(?:StaticText|Heading|GenericElement|Link)$/.test(m[3]) && (m[5] || m[4])) {
      stack.at(-1)!.node.children.push({ el: { role: m[3], label: m[5] || m[4], index: -1, depth: indent, actions: [] }, children: [] });
    }
  }
  return roots;
}
const flatten = (n: Node): AxElement[] => [n.el, ...n.children.flatMap(flatten)];
const pieces = (els: AxElement[]) => els.filter(e => /^AX(StaticText|Heading|GenericElement|Link)$/.test(e.role)).map(label).filter(Boolean);
const age = /\s*(?:[·•]\s*)?(?:\d+\s*(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?) ago|\d+[smhdw]|just now)$/i;
const reply = /^Reply to message from (.+)$/i;
const details = /^Open the details .*\bchat$/i;


export function instagramUrl(els: AxElement[]) {
  return els.some(e => e.role === "AXTextField" && /address|location/i.test(e.label ?? "") && !inWebPage(els, e)
    && /^(?:https:\/\/)?(?:www\.)?instagram\.com\/(?:direct|accounts\/login)(?:\/|$)/i.test(e.value ?? ""));
}

export function instagramAccount(els: AxElement[]) {
  const end = els.findIndex(e => e.role === "AXButton" && /^new message$/i.test(label(e)));
  if (end < 0) return undefined;
  const accounts = new Set<string>();
  for (const e of els.slice(0, end)) {
    const m = e.role === "AXLink" ? /^([\w.]+)['’]s profile picture$/i.exec(label(e))
      : e.role === "AXButton" ? /^@?([\w.]+) down \w+ icon$/i.exec(label(e)) : null;
    if (m) accounts.add(accountKey(m[1]));
  }
  if (accounts.size > 1) fail("wrong_account");
  return [...accounts][0];
}

export function isOpen(els: AxElement[], name: string) {
  if (!els.some(isComposer)) return false;
  const detailIndex = els.findIndex(e => e.role === "AXButton" && details.test(label(e)));
  const win = els.find(e => e.role === "AXWebArea" && e.frame)?.frame ?? els.find(e => e.role === "AXWindow")?.frame;
  return els.some((e, i) => {
    const text = label(e);
    if (key(text.replace(/^(?:Conversation|Messages) with /i, "")) !== key(name)) return false;
    if (e.role === "AXHeading" || e.role === "AXWindow") return true;
    if (!/^AX(Button|Link|StaticText)$/.test(e.role)) return false;
    if (detailIndex >= 0 && i < detailIndex && i >= detailIndex - 4 && e.role === "AXLink") return true;
    return !!(win && e.frame && e.frame.y >= win.y && e.frame.y < win.y + 100 && e.frame.x > win.x + 0.30 * win.w);
  });
}

export function parseChats(app: ChatApp, obs: Observation) {
  const all = windowElements(obs);
  const instagram = app === "instagram";
  if (instagram && !instagramUrl(all)) fail("no_app");
  const els = instagram ? all.filter(e => inWebPage(all, e)) : all;
  if (els.some(e => /^(?:log in|sign in|scan .+qr code.*)$/i.test(label(e)) && /^AX(Button|Heading)$/.test(e.role))) fail("not_signed_in");
  if (obs.truncated || obs.degraded || !els.length || els.some(e => /^AX(Dialog|Sheet|Alert)$/.test(e.role))) fail("unreadable");
  const account = instagram ? instagramAccount(els) : undefined;
  if (instagram && !account) fail("unreadable");
  const rows: { id: string; name: string; token: string; preview: string; unread: boolean }[] = [];
  const messages: { sender: string; fromMe: boolean | null; text: string; id: string }[] = [];
  const counts = new Map<string, number>();
  function add(sender: string, body: string, stamp: string) {
    const text = body.trim();
    if (!text || !sender) return;
    const fromMe = /^(you|me)$/i.test(sender) || (!!account && accountKey(sender) === account);
    const base = hash(app, account, sender, text, stamp);
    const occurrence = (counts.get(base) ?? 0) + 1;
    counts.set(base, occurrence);
    messages.push({ sender, fromMe, text, id: hash(base, occurrence) });
  }
  const visit = (n: Node) => {
    const e = n.el;
    const raw = label(e);
    const row = /^AX(Row|Cell|ListItem)$/.test(e.role);
    const sidebar = instagram && /^AX(Button|CheckBox)$/.test(e.role) && age.test(raw) && !/new message requests? from/i.test(raw);
    const nativeBubble = !instagram && e.role === "AXStaticText" && /^(Your message|Message from [^,]+), (.+), (\d+:\d\d(?: [AP]M)?)\b/i.exec(raw);
    if (nativeBubble) {
      add(/^your/i.test(nativeBubble[1]) ? "You" : nativeBubble[1].slice(13), nativeBubble[2], nativeBubble[3]);
      return;
    }
    if (row || sidebar || e.role === "AXGroup") {
      const group = flatten(n);
      const texts = pieces(group.slice(1));
      const actions = group.filter(x => x.role === "AXButton" && reply.test(label(x)));
      const action = actions.length === 1 && !group.some(isComposer) && (row || !n.children.some(c => c.el.role === "AXRow")) ? actions[0] : undefined;
      const native = instagram ? null : /^(?:message )?from (.+?)(?:,|:|$)\s*(.*)$/i.exec(raw);
      if (action || native) {
        const sender = action ? reply.exec(label(action))![1] : native![1];
        const stamp = texts.find(t => /^(?:\d+:\d\d(?: [AP]M)?|\w{3} \d+:\d\d [AP]M)$/i.test(t)) ?? "";
        const content = texts.filter(t => t !== sender && t !== stamp);
        // A row contains one message. A parent group may span the entire transcript.
        if (content.length || native) {
          add(sender, native && native[2] || content.join(" "), stamp);
          return;
        }
      }
      const inChatList = !instagram && row && group.every(x => !isComposer(x)) && /^(?:chat|conversation)[: ,]/i.test(raw);
      if ((sidebar || inChatList) && e.token) {
        const clean = raw.replace(/^(?:(?:chat|conversation)[:,]? |unread )/i, "").replace(age, "").trim();
        const name = texts.find(t => clean.startsWith(t) && t !== clean && !/^unread$/i.test(t))
          ?? clean.split(/\n|, | · | (?=You: )/i)[0];
        if (!name || (name === clean && sidebar)) return;
        const preview = clean.slice(name.length).replace(/^[,·\s]+/, "");
        rows.push({ id: hash(app, account, key(name)), name, token: e.token, preview, unread: /\bunread\b/i.test(raw) });
        return;
      }
    }
    n.children.forEach(visit);
  };
  tree(obs, els).forEach(visit);
  if (!rows.length && !els.some(e => /^no (?:chats|messages|conversations)$/i.test(label(e)))) fail("unreadable");
  const boxes = els.filter(isComposer);
  const send = els.filter(e => e.token && e.role === "AXButton" && /^send$/i.test(label(e)));
  return { account, rows, messages, els: [...obs.elements.filter(e => e.role === "AXWindow"), ...els], box: boxes.length === 1 ? boxes[0] : undefined, send };
}
