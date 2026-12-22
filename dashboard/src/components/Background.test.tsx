// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { BriefEntry, OniApi } from "../api";
import { Background } from "./Background";

beforeEach(() => { vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true); });
afterEach(() => vi.unstubAllGlobals());

async function shown(entry: Partial<BriefEntry>): Promise<string> {
  const history = [{ id: 1, created_at: 1_800_000_000, text: "", delivered: 0, note: "", ...entry }];
  const api = {
    brief: async () => ({ settings: { enabled: true, hour: 8, quiet_start: 23, quiet_end: 7 }, history }),
    alerts: async () => ({ settings: { enabled: false, quiet_start: 23, quiet_end: 7, lead_minutes: 30 }, history: [] }),
  } as unknown as OniApi;
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Background api={api} />));
    return host.querySelector("li.card")?.textContent ?? "";
  } finally {
    act(() => root.unmount());
  }
}

it("says a failed brief failed", async () => {
  const text = await shown({ note: "failed: Not logged in" });
  expect(text).toContain("Not logged in");
  expect(text).toContain("(the brief failed)");
  expect(text).not.toContain("nothing to report");
});

it("says there was nothing to report only when that is what the brief found", async () => {
  expect(await shown({ delivered: 1, note: "nothing worth saying" })).toContain("(nothing to report)");
  expect(await shown({ text: "- Lecture 10:00", delivered: 1 })).toContain("- Lecture 10:00");
});
