// Opens, moves on and closes windows for Stage without giving the browser the front: only an extension can do that, a window
// made in any other way activates the browser. Stage writes connect.json (port and token) next to this file at every start.
let socket;

const active = async (win) => (await chrome.tabs.query({ windowId: win, active: true }))[0]?.id;
const DO = {
  open: async ({ urls }) => ({ win: (await chrome.windows.create({ ...(urls.length ? { url: urls } : {}), focused: false })).id }),
  // a hidden window describes a page in a new tab at once (0.4 s), and one loaded over another page only after up to 1.7 s
  go: async ({ win, url }) => { const old = await active(win); await chrome.tabs.create({ windowId: win, url, active: true }); await chrome.tabs.remove(old); return {}; },
  // a page that was not described at all: the same page, with its history, in a new tab
  wake: async ({ win }) => {
    const old = await active(win), copy = await chrome.tabs.duplicate(old);
    await chrome.tabs.update(copy.id, { active: true });
    await chrome.tabs.remove(old);
    return {};
  },
  update: async () => { setTimeout(() => chrome.runtime.reload(), 100); return {}; }, // Stage has put a newer version in this folder
  close: async ({ win }) => { await chrome.windows.remove(win); return {}; },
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
