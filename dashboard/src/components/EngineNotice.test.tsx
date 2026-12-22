// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Health } from "@/api";
import { clock, EngineNotice } from "./EngineNotice";

const at = (h: number, m: number, day = 22) => new Date(2026, 11, day, h, m).getTime() / 1000;
const health = (over: Partial<Health>): Health => ({
  status: "ok", engine: "claude", active_turns: [], outage: null, answering: "claude", claude_blocked: null, defer_background: false, defer_housekeeping: false,
  usage: { five_hour: 0.3, seven_day: 0.4, status: "allowed", resets_at: at(18, 5) }, codex: { available: true, ready: true, back_at: null }, ...over,
});
const login = { kind: "login" as const, since: at(14, 5), message: "Failed to authenticate", next_probe_at: at(15, 5) };

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers({ now: new Date(2026, 11, 22, 15, 0), toFake: ["Date"] });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function text(over: Partial<Health>): string | undefined {
  const host = document.createElement("div"), root = createRoot(host);
  try { act(() => root.render(<EngineNotice health={health(over)} />)); return host.querySelector('[role="status"]')?.textContent; }
  finally { act(() => root.unmount()); }
}

it("says nothing while Claude answers", () => { expect(text({})).toBeUndefined(); });

it("says Codex answers an expired login, what alone waits, and the command that brings Claude back", () => {
  expect(text({ answering: "codex", claude_blocked: "login", outage: login, defer_housekeeping: true }))
    .toBe("Codex is answering for now. Claude's login has expired (since 14:05). Only the memory pass and the Working Logs wait for Claude. To bring Claude back, run claude auth login in Terminal on the Mac.");
});

it("says until when Codex answers a usage limit, and that automations wait only if they do", () => {
  const limit = { answering: "codex", claude_blocked: "rate_limit", defer_housekeeping: true } as const;
  expect(text(limit)).toBe("Codex is answering until 18:05. Claude's usage limit resets then. Only the memory pass and the Working Logs wait until then.");
  expect(text({ ...limit, defer_background: true })).toContain("Automations, the brief, the memory pass and the Working Logs wait until then.");
});

it("says when neither can answer, and when that changes", () => {
  const line = text({ claude_blocked: "login", outage: login, defer_background: true, codex: { available: true, ready: false, back_at: at(17, 30) } });
  expect(line).toContain("Oni can't answer right now. Claude's login has expired (since 14:05), and Codex can't step in before 17:30.");
  expect(line).toContain("claude auth login");
  expect(text({ claude_blocked: "rate_limit", codex: { available: true, ready: false, back_at: null } })).toContain("Claude is at its usage limit until 18:05, and Codex can't step in.");
});

it("without Codex, says what is wrong and that Oni can't answer", () => {
  const codex = { available: false, ready: true, back_at: null };
  expect(text({ claude_blocked: "login", outage: login, defer_background: true, codex })).toMatch(/^Claude's login has expired \(since 14:05\)\. Oni can't answer until you sign in\..*To fix it, run claude auth login/);
  expect(text({ claude_blocked: "rate_limit", codex })).toBe("Claude is at its usage limit until 18:05. Oni can't answer until then.");
});

it("says when it checks again if Claude itself is down", () => {
  const line = text({ outage: { kind: "engine", since: at(23, 40, 21), message: "timeout", next_probe_at: at(15, 20) }, defer_background: true });
  expect(line).toContain("Claude can't run right now (since 21 Dec, 23:40).");
  expect(line).toContain("checks again at 15:20");
  expect(line).not.toContain("auth login");
});

it("shows the date only when it was not today", () => { expect(clock(at(9, 3))).toBe("09:03"); });
