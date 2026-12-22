// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Outage } from "../api";
import { clock, OutageBanner } from "./OutageBanner";

const at = (h: number, m: number, day = 22) => new Date(2026, 11, day, h, m).getTime() / 1000;

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers({ now: new Date(2026, 11, 22, 15, 0), toFake: ["Date"] });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

function text(outage: Outage): string {
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    act(() => root.render(<OutageBanner outage={outage} />));
    return host.querySelector('[role="status"]')?.textContent ?? "";
  } finally {
    act(() => root.unmount());
  }
}

it("says an expired login is the problem, since when, what is paused and the command that fixes it", () => {
  expect(text({ kind: "login", since: at(14, 5), message: "Failed to authenticate", next_probe_at: at(15, 5) }))
    .toBe("Claude's login has expired (since 14:05). Background jobs are paused. To fix it, run claude auth login in Terminal on the Mac.");
});

it("says when it checks again if Claude itself is down", () => {
  const line = text({ kind: "engine", since: at(23, 40, 21), message: "timeout", next_probe_at: at(15, 20) });
  expect(line).toContain("Claude can't run right now (since 21 Dec, 23:40)");
  expect(line).toContain("checks again at 15:20");
  expect(line).not.toContain("auth login");
});

it("shows the date only when it was not today", () => {
  expect(clock(at(9, 3))).toBe("09:03");
});
