import { afterEach, expect, it, vi } from "vitest";
import { fetchAutomationRuns } from "./api";

afterEach(() => vi.unstubAllGlobals());

it("shows each automation run as it really ended", async () => {
  const statuses = ["done", "error", "interrupted", "running"];
  vi.stubGlobal("fetch", vi.fn(async (url: string | URL | Request) => Response.json(
    String(url).endsWith("/runs")
      ? statuses.map((status, i) => ({ started_at: 1000 - i, status, summary: `was ${status}` }))
      : [{ id: "a1", name: "Ping", goal: "say hi", hour: 9, pre_approved: [], enabled: true, last_run: null }],
  )));
  const runs = await fetchAutomationRuns();
  expect(runs.map((r) => [r.outcome, r.detail])).toEqual([
    ["fired", "was done"], ["error", "was error"], ["interrupted", "was interrupted"], ["running", "was running"],
  ]);
});
