// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import CostPanel, { ago, resetsIn, usd } from "./CostPanel";

const now = 1_800_000_000;
const allOn = { claude_five_hour: true, claude_week: true, codex: true, elevenlabs: true, runpod: true };

describe("CostPanel", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows every provider, and a failing one only on its own card", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const t = Date.now() / 1000;
    const body = {
      read_at: t,
      claude: { five_hour: 0.42, seven_day: 0.1, status: "allowed", resets_at: null, seen_at: t },
      codex: { five_hour: { used: 0.87, window_minutes: 300, resets_at: t + 7200 }, weekly: { used: 0.14, window_minutes: 10080, resets_at: null }, seen_at: t },
      elevenlabs: { error: "ElevenLabs refused the balance check (401)." },
      runpod: { month: "2026-12", spent: 1.5, cap: 20, balance: 4.25, spend_per_hour: 0 },
      caps: allOn,
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(String(url).includes("/cost/use") ? { since: null, today: {}, week: {} } : body)));
    const host = document.createElement("div");
    const root = createRoot(host);
    try {
      await act(async () => root.render(<CostPanel />));
      const meters = [...host.querySelectorAll('[role="meter"]')].map((m) => [m.getAttribute("aria-label"), m.getAttribute("aria-valuenow")]);
      expect(meters).toEqual([["5-hour window", "42"], ["7-day window", "10"], ["5-hour window", "87"], ["7-day window", "14"], ["Oni's monthly cap", "8"]]);
      const text = host.textContent ?? "";
      expect(text).toContain("ElevenLabs refused the balance check (401).");
      expect(text).toContain("$1.50 of $20.00 spent");
      expect(text).toContain("resets in 2h");
      expect(host.querySelector('[data-testid="runpod-balance"]')?.textContent).toBe("$4.25");
      expect(text).not.toMatch(/Langfuse/);
      expect(text).toContain("Nothing is counted yet.");
    } finally {
      act(() => root.unmount());
    }
  });

  it("switches a cap at once, and asks before it lets RunPod spend without one", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const sent: unknown[] = [];
    let caps = { ...allOn };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") { const change = JSON.parse(String(init.body)); sent.push(change); caps = { ...caps, ...change }; return Response.json(caps); }
      return Response.json(String(url).includes("/cost/use") ? { since: null, today: {}, week: {} } : { read_at: 1, claude: { five_hour: 0.8, seven_day: 0.7 }, codex: {}, elevenlabs: {}, runpod: { spent: 1.5, cap: 20 }, caps });
    }));
    const host = document.createElement("div"), root = createRoot(host);
    document.body.append(host);
    const toggle = (label: string) => [...host.querySelectorAll<HTMLLabelElement>("label.switch")].find((l) => l.textContent?.includes(label))!.querySelector("input")!;
    try {
      await act(async () => root.render(<CostPanel />));
      await act(async () => toggle("70% of the 5 hours").click());
      expect(sent).toEqual([{ claude_five_hour: false }]);
      expect(toggle("70% of the 5 hours").checked).toBe(false);
      await act(async () => toggle("$20.00 a month").click());
      expect(sent).toHaveLength(1);
      expect(toggle("$20.00 a month").checked).toBe(true);
      await act(async () => [...host.querySelectorAll("button")].find((b) => b.textContent === "Switch it off")!.click());
      expect(sent[1]).toEqual({ runpod: false });
      expect(host.textContent).toContain("Spent this month, with no cap");
    } finally {
      act(() => root.unmount());
      host.remove();
    }
  });

  it("formats reset and age times", () => {
    expect(resetsIn(now + 2 * 3600 + 14 * 60, now)).toBe("in 2h 14m");
    expect(resetsIn(now + 3 * 86400 + 4 * 3600, now)).toBe("in 3d 4h");
    expect(resetsIn(null, now)).toBeNull();
    expect(ago(now - 30, now)).toBe("just now");
    expect(ago(now - 600, now)).toBe("10 min ago");
  });

  it("never shows negative zero for a balance a fraction of a cent below zero", () => {
    expect(usd(-0.0031)).toBe("$0.00");
    expect(usd(4.25)).toBe("$4.25");
    expect(usd(-1.5)).toBe("-$1.50");
    expect(usd(undefined)).toBe("—");
  });
});
