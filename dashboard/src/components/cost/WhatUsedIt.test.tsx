// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { EngineUse, UseGroup } from "@/lib/api";
import { percent, said, top, WhatUsedIt } from "./WhatUsedIt";

const group = (name: string | null, share: number, turns = 3): UseGroup => ({ name, share, turns, fresh: 10, cache_read: 9000, cache_write: 1000, output: 500 });
const use = (kinds: UseGroup[], spaces: UseGroup[]): EngineUse => ({ ...group("", 1, 9), cache_share: 0.9, kinds, spaces, models: [group("claude-sonnet", 1)] });

describe("what used the limits", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("names the biggest consumer in words, as an estimate", () => {
    const u = use([group("chat", 0.62, 14), group("sweep", 0.38, 40)], [group("Kelpie", 0.5), group(null, 0.38)]);
    expect(said(u, "Claude", "today")).toBe("Chat used the most today: about 62% of what Oni took from Claude, with 14 messages. The Space that used the most is Kelpie, with about 50%.");
    expect(said(use([group("sweep", 1, 1)], [group(null, 1)]), "Claude", "today")).toBe("Oni used Claude for one thing today: Memory passes, with 1 run.");
  });

  it("folds a long tail and never calls a small share nothing", () => {
    const folded = top(Array.from({ length: 9 }, (_, i) => group(`S${i}`, 0.1)));
    expect([folded.rows.length, folded.rest]).toEqual([5, 4]);
    expect(folded.restShare).toBeCloseTo(0.4);
    expect(top([group("a", 1)]).rest).toBe(0);
    expect([percent(0.004), percent(0), percent(0.126)]).toEqual(["<1%", "0%", "13%"]);
  });

  it("switches between today and the week, and shows no money", async () => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    const body = { since: 1_800_000_000, today: {}, week: { claude: use([group("talk", 0.7), group("brief", 0.3)], [group("none", 0.7), group(null, 0.3)]) } };
    vi.stubGlobal("fetch", vi.fn(async () => Response.json(body)));
    const host = document.createElement("div"), root = createRoot(host);
    try {
      await act(async () => root.render(<WhatUsedIt />));
      expect(host.textContent).toContain("Oni has used nothing today.");
      await act(async () => [...host.querySelectorAll("button")].find((b) => b.textContent === "Last 7 days")!.click());
      const text = host.textContent ?? "";
      expect(text).toContain("Talk used the most in the last 7 days");
      expect(text).toContain("90% of what Claude read came from its cache");
      expect(text).toContain("estimates");
      expect(text).not.toMatch(/[$€£]/);
      expect(host.querySelectorAll("table")).toHaveLength(3);
    } finally { act(() => root.unmount()); }
  });
});
