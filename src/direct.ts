// On-demand Direct in its own profile. No inbox timer, no borrowing a personal tab.
import { fail, hash, key } from "./chatTree.ts";
import { AgentBrowser, parseOutline, REFUSED, type Snapshot } from "./webform.ts";

const browser = new AgentBrowser({ session: "Direct", profile: "oni-direct" });
const norm = (s: string) => s.normalize("NFC").trim().replace(/\s+/gu, " ");

// Instagram can draw an emoji as a picture, which reads as "[image]" or as nothing. Then the words have to match.
const words = (s: string) => norm(s.replace(/\[image\]|[\p{Extended_Pictographic}\p{Emoji_Modifier}\p{Regional_Indicator}\u200d\ufe0f]/gu, " "));
const same = (shown: string, text: string) => norm(shown) === norm(text) || (/[\p{Extended_Pictographic}\p{Regional_Indicator}]/u.test(text) && !/[\p{Extended_Pictographic}\p{Regional_Indicator}]/u.test(shown) && !!words(text) && words(shown) === words(text));

export function directPage(s: Snapshot, account: string) {
  const url = s.page?.url ?? "";
  if (/^https:\/\/www\.instagram\.com\/accounts\//.test(url)) fail("not_signed_in");
  if (url.startsWith("https://www.instagram.com/") &&
      s.refs?.some(r => r.role === "button" && /^log in$/i.test(r.name ?? ""))) fail("not_signed_in");
  const path = /^https:\/\/www\.instagram\.com\/direct\/(inbox|t\/\d+)\/?(?:\?.*)?$/.exec(url)?.[1];
  if (!path) fail("no_app");
  const nodes = parseOutline(s.outline ?? "");
  const refs = s.refs ?? [];
  const buttons = (label: string) => refs.filter(r => r.role === "button" && r.name === label);
  const start = nodes.findIndex(n => n.role === "button" && n.name === "New message");
  const accounts = nodes.slice(0, start).filter(n => n.role === "button")
    .map(n => /^@?([\w.]+) down \w+ icon$/i.exec(n.name)?.[1]).filter(Boolean);
  if (start < 0 || accounts.length !== 1) fail("unreadable");
  if (key(accounts[0]!) !== account) fail("wrong_account");
  const rows: {name:string; id:string; preview:string; unread:boolean; ref?:string}[] = [];
  const messages: {sender:string; text:string; fromMe:boolean; id:string}[] = [];
  let header = "";
  // A group has "Open the details pane of the chat" at the top; a chat with one person has "Conversation information".
  const detail = nodes.findIndex(n => n.role === "button" && /^(?:Open the details .*chat|Conversation information)$/i.test(n.name));
  for (let i = start + 1; i < nodes.length; i++) {
    const n = nodes[i];
    if (i > detail && detail >= 0 && n.role === "heading" && !header) header = n.name;
    if (n.role === "button" && (detail < 0 || i < detail)) {
      const parts: string[] = [];
      for (let j = i+1; j < nodes.length && !/^(button|textbox|article)$/.test(nodes[j].role); j++) {
        const child = nodes[j];
        if (child.role === "statictext" && child.name) parts.push(child.name);
        if (child.role !== "abbr") continue;
        if (parts.length === 2) {
          const [name, preview] = parts;
          const matches = buttons(n.name);
          rows.push({name, preview, id:hash("direct",account,key(name)), unread:/\bunread\b/i.test(n.name),
            ref:matches.length === 1 ? matches[0].ref : undefined});
        }
        break;
      }
    }
    if (n.role === "article" && n.name && detail >= 0 && i > detail) {
      for (let j=i+1; j<nodes.length && !/^(article|textbox)$/.test(nodes[j].role); j++) {
        const sender = nodes[j].role === "image" && /^Reply to message from (.+)$/i.exec(nodes[j].name)?.[1];
        if (!sender) continue;
        const text = n.name;
        const fromMe = key(sender).replace(/^@/,"") === account;
        messages.push({sender,text,fromMe,id:hash(account,path,sender,text,messages.filter(m=>m.text===text && m.sender===sender).length)});
        break;
      }
    }
  }
  const composer = (label:string) => /^message(?:…|\.\.\.)?$/i.test(label);
  const boxes = refs.filter(r => r.role === "textbox" && composer(r.name ?? ""));
  const box = boxes.length === 1 ? boxes[0] : undefined;
  const pos = nodes.findIndex(n => n.role === "textbox" && composer(n.name));
  const contents = [];
  for (let j=pos+1; pos>=0 && j<nodes.length && !/^(button|textbox)$/.test(nodes[j].role); j++) {
    if (nodes[j].role==="statictext") contents.push(nodes[j].name);
    if (nodes[j].role==="image") contents.push(/\p{Extended_Pictographic}/u.test(nodes[j].name) ? nodes[j].name : "[image]");
  }
  const draft = String(box?.value || nodes[pos]?.value || contents.join(" "));
  const send = buttons("Send");
  // Whose chat this is, from the page's own links to their profile. Display names can repeat, handles cannot.
  const people = [...new Set(nodes.map(n => n.role === "link" && /^Open the profile page of @?([\w.]+)$/.exec(n.name)?.[1]).filter(Boolean))] as string[];
  const group = detail >= 0 && nodes[detail].name !== "Conversation information";
  return {path, rows, header, messages, box, draft, send, people, group, started: detail >= 0};
}

export type DirectBrowser = Pick<AgentBrowser,"inbox"|"directInput"> & Partial<Pick<AgentBrowser,"look">>;

/** Find one account by its exact handle in Direct's search and open the chat with it. Types only into the search box. */
async function openHandle(handle: string, client: DirectBrowser, check: () => Promise<void>, pause: number) {
  const look = async () => { await check(); return (client.look ?? client.inbox).call(client); };
  let typed = false;
  for (let i = 0; i < 6 && !typed; i++) {
    const boxes = (await look()).refs?.filter(r => r.role === "textbox" && /^search$/i.test(r.name ?? "")) ?? [];
    // Live, the first try is refused and the next one works. A refusal did nothing, and this is only a search.
    if (boxes.length === 1) typed = await client.directInput(boxes[0].ref, handle).then(() => true, (e:Error) => { if (e.message !== REFUSED) throw e; return false; });
    if (!typed) await Bun.sleep(pause);
  }
  if (!typed) fail("unreadable");
  for (let i = 0; i < 12; i++) {
    await Bun.sleep(pause);
    const s = await look();
    const nodes = parseOutline(s.outline ?? "");
    const hits = nodes.filter((n, k) => {
      if (n.role !== "button" || !n.name.startsWith("User avatar")) return false;
      const shown: string[] = [];  // the account's name and handle, then its bio, which could hold anyone's handle
      for (let j = k+1; j < nodes.length && !/^(button|heading)$/.test(nodes[j].role); j++) if (nodes[j].role === "statictext") shown.push(nodes[j].name);
      return shown.slice(0, 2).some(t => key(t) === handle);
    });
    if (!hits.length) continue;
    const refs = s.refs?.filter(r => r.role === "button" && r.name === hits[0].name) ?? [];
    if (hits.length > 1 || refs.length !== 1) fail("ambiguous");
    await client.directInput(refs[0].ref);
    return;
  }
  fail("no_chat");
}

export async function directChat(op: "list"|"read"|"send", account:string, name:string, id:string|undefined,
  limit:number, text:string, check:()=>Promise<void>, claim:()=>void, attempt:()=>void, confirm:()=>void,
  client: DirectBrowser = browser, pause = 400) {
  async function read() {
    await check();
    const snapshot = await client.inbox();
    await check();
    return directPage(snapshot, account);
  }
  let page = await read();
  const summary = ({name,id,preview,unread}:typeof page.rows[number]) => ({name,id,preview,unread});
  if (op === "list") return {ok:true,account,chats:page.rows.map(summary)};
  const handle = /^@([\w.]{1,30})$/.exec(name.trim())?.[1]?.toLowerCase();
  if (handle === account) fail("no_chat");
  const matches = handle ? [] : page.rows.filter(r=>key(r.name)===key(name));
  if (matches.length>1) fail("ambiguous");
  const row = handle ? {name:"@"+handle, id:"", preview:"", unread:false, ref:undefined} : matches[0];
  if (!row || (id && id!==row.id)) fail("no_chat");
  const open = () => page.path!=="inbox" && page.box && (handle
    ? !page.group && page.people.length===1 && key(page.people[0])===handle
    : key(page.header)===key(name) && page.rows.filter(r=>r.id===row.id).length===1);
  if (!open()) {
    if (handle) await openHandle(handle, client, check, pause);
    else if (!row.ref) fail("ambiguous");
    else await client.directInput(row.ref);
    for (let i=0;i<6 && !open();i++) {
      await Bun.sleep(300);
      page=await read();
    }
  }
  if (!open()) fail("unreadable");
  if (op==="read") {
    if (!page.messages.length && (!handle || page.started)) fail("unreadable");  // a new chat with someone is empty
    return {ok:true,account,chat:summary(row),messages:page.messages.slice(-limit)};
  }
  if (page.draft || page.send.length) fail("text_in_box");
  const path=page.path;
  claim();
  if (/[\r\n]/.test(text)) attempt();
  await client.directInput(page.box!.ref,text);
  page=await read();
  if (!open() || path!==page.path || !same(page.draft,text) || page.send.length!==1) {
    // Only clear an exact draft we just entered in the same thread. Never clear a substring.
    if (open() && path===page.path && page.draft===text) await client.directInput(page.box!.ref,"").catch(()=>{});
    fail("unreadable");
  }
  const old=new Set(page.messages.map(m=>m.id));
  attempt();
  const press = () => client.directInput(page.send[0]!.ref).then(()=>true,(e:Error)=>{ if (e.message!==REFUSED) throw e; return false; });
  if (!await press()) {
    // The browser refused the click (live: the page had just redrawn its Send button). A sent message leaves the box
    // empty, so while the box still holds exactly our text nothing went out, and one press on the new button is safe.
    await Bun.sleep(500);
    page=await read();
    const unsent = () => open() && path===page.path && same(page.draft,text) && page.send.length===1 && page.messages.every(m=>old.has(m.id));
    if (unsent()) await press();
  }
  for (let i=0;i<5;i++) {
    await Bun.sleep(300);
    page=await read();
    if (!open() || path!==page.path) fail("unreadable");
    if (!page.draft && page.messages.some(m=>m.fromMe && same(m.text,text) && !old.has(m.id))) {
      confirm();
      return {ok:true,sent:true};
    }
  }
  fail("unreadable");
}
