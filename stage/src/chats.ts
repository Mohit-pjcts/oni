// Model-free, serialized by the panel's normal input lane. No screen or text
// logging. A durable claim is committed before the first possible send.
import { type DirectBrowser, directChat } from "./direct.ts";
import { Database } from "bun:sqlite";
import { mkdirSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import type { Driver } from "./contracts.ts";
import { windowsOf } from "./apps.ts";
import { showsPrompt } from "./perceive.ts";
import { enterForbidden, typingForbidden, secretText } from "./safety.ts";
import { type ChatApp, ChatError, type Code, fail, hash, isOpen, key, parseChats, placeholderText } from "./chatTree.ts";

type Operation = "list" | "read" | "send";
type Request = Record<string, unknown>;
const applications = { whatsapp: "WhatsApp", imessage: "Messages" };
const session = "Chats";
const normalized = (s?: string) => (s ?? "").normalize("NFC").trim().replace(/\s+/gu, " ");


export function failure(code: Code, send: boolean, uncertain = false) {
  return { ok: false, code, error: code.replaceAll("_", " "), ...(send ? { sent: uncertain ? "unknown" : false } : {}) };
}

function ledger(path: string) {
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  const db = new Database(path);
  db.run("PRAGMA journal_mode=WAL");
  db.run("PRAGMA synchronous=FULL");
  db.run("CREATE TABLE IF NOT EXISTS sends (id TEXT PRIMARY KEY, request TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0)");
  return db;
}

export async function chatOperation(op: Operation, body: Request, driver: Driver, locked: () => Promise<boolean>, signal: AbortSignal,
  dbPath = join(dirname(process.env.STAGE_SERVER_FILE ?? join(homedir(), "Library/Application Support/Stage/server.json")), "chat.sqlite"),
  direct?: DirectBrowser) {
  const sending = op === "send";
  let attempted = false;
  let db: Database | undefined;
  let started = false;
  try {
    const app = (typeof body.app === "string" ? key(body.app) : "") as ChatApp;
    if (app !== "instagram" && !Object.hasOwn(applications, app)) fail("no_app");
    const name = typeof body.chat === "string" ? body.chat.trim() : "";
    if (op !== "list" && !name) fail("no_chat");
    if (body.id !== undefined && (typeof body.id !== "string" || !body.id.trim())) fail("error");
    const limit = body.limit ?? 12;
    if (typeof limit !== "number" || !Number.isInteger(limit) || limit < 1 || limit > 100) fail("error");
    if (body.account !== undefined && (typeof body.account !== "string" || !body.account.trim())) fail("wrong_account");
    const expected = typeof body.account === "string" ? key(body.account).replace(/^@/, "") : undefined;
    const text = typeof body.text === "string" ? body.text : "";
    const id = hash(body.clientRunId);
    const request = hash(app, name, body.id, text, expected);
    if (sending) {
      if (typeof body.clientRunId !== "string" || !body.clientRunId.trim() || body.clientRunId.length > 256
        || !text.trim() || text.length > 4000 || placeholderText(text) || secretText(text)) fail("error");
      db = ledger(dbPath);
      const previous = db.query<{ request: string; confirmed: number }, [string]>("SELECT request,confirmed FROM sends WHERE id=?").get(id);
      if (previous) return previous.request === request && previous.confirmed ? { ok: true, sent: true } : failure("error", true, true);
    }
    const check = async () => {
      if (await locked()) fail("locked");
      if (signal.aborted) fail("stopped");
    };
    await check();
    if (app === "instagram") {
      if (!expected) fail("wrong_account");
      return await directChat(op, expected, name, body.id as string | undefined, limit, text, check, () => {
        if (!db!.query("INSERT OR IGNORE INTO sends(id,request) VALUES(?,?)").run(id, request).changes) {
          attempted = true;
          fail("error");
        }
      }, () => { attempted = true; }, () => { db!.query("UPDATE sends SET confirmed=1 WHERE id=?").run(id); }, direct);
    }
    const windows = await windowsOf(driver, applications[app]);
    if (!windows.length) fail("no_app");
    if (windows.length > 1) fail("ambiguous");
    const w = windows[0];
    started = true;
    await driver.ensureSession(session);
    const observe = (win: typeof w) => driver.observe(session, win, { timeoutMs: 5000, exact: true });
    let page = parseChats(app, await observe(w));
    const account = page.account;
    if (expected !== undefined && account !== expected) fail("wrong_account");
    const summary = ({ id, name, preview, unread }: typeof page.rows[number]) => ({ id, name, preview, unread });
    if (op === "list") return { ok: true, account, chats: page.rows.map(summary) };
    const target = () => {
      if (page.account !== account) fail("wrong_account");
      const matches = page.rows.filter(c => key(c.name) === key(name));
      if (matches.length > 1) fail("ambiguous");
      if (!matches.length || body.id !== undefined && matches[0].id !== body.id) fail("no_chat");
      return matches[0];
    };
    const chat = target();
    const open = () => page.box && isOpen(page.els, name);
    async function refresh() {
      if (signal.aborted) fail("stopped");
      page = parseChats(app, await observe(w));
      target();
    }
    if (!open()) {
      await check();
      await driver.click(session, w, chat.token);
      for (let i = 0; i < 4 && !open(); ++i) {
        await Bun.sleep(180);
        await refresh();
      }
      if (!open()) fail("unreadable");
    }
    if (!sending) {
      if (!page.messages.length) fail("unreadable");
      return { ok: true, account, chat: summary(chat), messages: page.messages.slice(-limit) };
    }
    const empty = () => !page.box?.value || showsPrompt(page.els, page.box);
    if (!empty()) fail("text_in_box");
    if (typingForbidden(page.box!.label ?? "") || key(text) === key(page.box!.label ?? "")) fail("error");
    await check();
    // A crash, stop or timeout from here on must never result in an automatic replay.
    if (!db!.query("INSERT OR IGNORE INTO sends(id,request) VALUES(?,?)").run(id, request).changes) return failure("error", true, true);

    attempted = /[\r\n]/.test(text);
    await driver.typeText(session, w, page.box!.token!, text, app === "whatsapp");
    await refresh();
    if (!open() || normalized(page.box!.value) !== normalized(text) || page.send.length > 1) fail("unreadable");
    const old = new Set(page.messages.map(m => m.id));
    await check();
    attempted = true;
    if (page.send.length) await driver.click(session, w, page.send[0].token!);
    else {
      if (enterForbidden(page.els, page.box!.token, "send a message")) fail("error");
      await driver.pressKey(session, w, "return", page.box!.token);
    }
    for (let i = 0; i < 4; ++i) {
      await Bun.sleep(180);
      await refresh();
      if (open() && empty() && page.messages.some(m => m.fromMe && normalized(m.text) === normalized(text) && !old.has(m.id))) {
        db!.query("UPDATE sends SET confirmed=1 WHERE id=?").run(id);
        return { ok: true, sent: true };
      }
    }
    fail("unreadable");
  } catch (err) {
    return failure(err instanceof ChatError ? err.code : "error", sending, attempted);
  } finally {
    db?.close();
    if (started) await driver.endSession(session).catch(() => {});
  }
}
