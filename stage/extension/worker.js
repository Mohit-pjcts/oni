// Opens, moves on and closes windows for Stage without giving the browser the front: only an extension can do that, a window
// made in any other way activates the browser. Stage writes connect.json (port and token) next to this file at every start.
let socket;

const active = async (win) => (await chrome.tabs.query({ windowId: win, active: true }))[0]?.id;

// The tabs that are Oni's: the ones made here, and the ones their pages opened during a job. A link the user clicks in another app
// can land in Oni's window (with one of Oni's tabs as its opener, so only the time tells them apart), and a page of theirs is never
// replaced or closed. Kept in the session: the browser stops this worker at times.
const kept = chrome.storage.session.get("tabs").then((s) => new Set(s.tabs ?? []));
const ours = async (...ids) => { const all = await kept; for (const id of ids) all.add(id); await chrome.storage.session.set({ tabs: [...all] }); };
const adopt = async (win) => { const all = await kept; for (const t of await chrome.tabs.query({ windowId: win })) if (all.has(t.openerTabId)) await ours(t.id); };
const drop = async (id) => { if ((await kept).has(id)) await chrome.tabs.remove(id); };

// The page is in. Stage must not look before that: a hidden page that is read while it loads is often not described for 10 s and more
const LONGEST = 1200;
const loaded = (id, longest = LONGEST) => new Promise((resolve) => {
  const end = () => { clearTimeout(late); chrome.tabs.onUpdated.removeListener(heard); resolve(); };
  const heard = (tab, change) => { if (tab === id && change.status === "complete") end(); };
  const late = setTimeout(end, longest);
  chrome.tabs.onUpdated.addListener(heard);
});

const DO = {
  // The first tab of a new window that nobody sees is often not described for 10 s, a tab made after it is at once: so the window
  // starts with an empty tab, which goes as soon as the pages have theirs
  open: async ({ urls }) => {
    const w = await chrome.windows.create({ ...(urls.length ? { url: "about:blank" } : {}), focused: false });
    const empty = (await chrome.tabs.query({ windowId: w.id })).map((t) => t.id);
    await ours(...empty);
    let done;
    for (const [i, url] of urls.entries()) {
      const { id } = await chrome.tabs.create({ windowId: w.id, url, active: i === 0 });
      if (i === 0) done = loaded(id);
      await ours(id);
    }
    if (urls.length) await chrome.tabs.remove(empty);
    await done;
    return { win: w.id };
  },
  // a hidden window describes a page in a new tab at once (0.4 s), and one loaded over another page only after up to 1.7 s
  go: async ({ win, url, fresh }) => {
    if (!fresh) await adopt(win);
    const old = await active(win);
    const id = (await chrome.tabs.create({ windowId: win, url, active: true })).id;
    const done = loaded(id);
    await ours(id);
    await drop(old);
    await done;
    return {};
  },
  // a slow page: answers when it is in, or after `longest`
  arrive: async ({ win, longest }) => {
    const id = await active(win), done = loaded(id, longest);
    if ((await chrome.tabs.get(id)).status !== "complete") await done;
    return {};
  },
  // the page that is there is shown anew, without loading it again: what a form led to would be lost by that
  turn: async ({ win }) => {
    const page = await active(win);
    const empty = (await chrome.tabs.create({ windowId: win, url: "about:blank", active: true })).id;
    await ours(empty);
    await chrome.tabs.update(page, { active: true });
    await chrome.tabs.remove(empty);
    return {};
  },
  update: async () => { setTimeout(() => chrome.runtime.reload(), 100); return {}; }, // Stage has put a newer version in this folder
  rest: async ({ win }) => { await adopt(win); return {}; }, // a job ended: what its pages opened is Oni's, what comes from now on is not
  close: async ({ win }) => {
    const all = await kept, tabs = (await chrome.tabs.query({ windowId: win })).map((t) => t.id);
    const mine = tabs.filter((id) => all.has(id));
    // tab by tab: Brave asks before it closes a window with several. With the last one the window goes; if any is the user's, it stays
    await chrome.tabs.remove(tabs.length === 1 ? tabs : mine);
    return {};
  },
  look: async ({ win }) => { const w = await chrome.windows.get(win); return { focused: w.focused }; },
};

async function connect() {
  if (socket && socket.readyState <= WebSocket.OPEN) return;
  try {
    const { port, token } = await (await fetch(chrome.runtime.getURL("connect.json"), { cache: "no-store" })).json();
    socket = new WebSocket(`ws://127.0.0.1:${port}/browser?token=${token}`);
  } catch { return; } // Stage has not started yet
  const mine = socket;
  mine.onopen = () => mine.send(JSON.stringify({ version: chrome.runtime.getManifest().version, hello: (navigator.userAgentData?.brands ?? []).map((b) => b.brand) }));
  mine.onclose = () => { if (socket === mine) { socket = undefined; setTimeout(connect, 2000); } };
  mine.onmessage = async (e) => {
    const m = JSON.parse(e.data);
    if (!DO[m.do]) return; // "ping": hearing from Stage every 20 s keeps this worker awake
    let answer;
    try { answer = await DO[m.do](m); } catch (x) { answer = { error: String(x?.message ?? x) }; }
    mine.send(JSON.stringify({ id: m.id, ...answer }));
  };
}

chrome.alarms.create("connect", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(connect);
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
