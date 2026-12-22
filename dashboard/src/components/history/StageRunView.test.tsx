// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { StageRunDetail } from "@/lib/api";
import { inWords } from "@/components/stream/Transcript";
import { StageRunView } from "./StageRunView";

let host: HTMLDivElement, root: Root;
beforeEach(() => { vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true); host = document.body.appendChild(document.createElement("div")); root = createRoot(host); });
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals(); });

const task = { id: "t1", agent: "helper-one", app: "Numbers", goal: "Export the bill", status: "failed", steps: 1, seconds: 4, exception: { code: "E_MENU", reason: "The Export menu was not there." } };
const detail = {
  summary: { run_id: "run-1", started_at: null, ended_at: null, command: "export it", brain: "fast", source: "api", client_run_id: null, status: "finished", totals: null, tasks: [task] },
  lines: [{ type: "step", taskId: "t1", step: 1, t: "2026-03-04T10:00:00Z", acted: "press File", items: [] }, { type: "from_next_month", note: "a kind of line nobody knows yet" }],
} as unknown as StageRunDetail;

it("tells a run in words, and keeps everything Stage logged behind one button", async () => {
  await act(async () => root.render(<StageRunView detail={detail} />));
  expect(host.textContent).toContain("Export the bill");
  expect(host.textContent).toContain("Failed in Numbers, 1 step in 4");
  expect(host.textContent).toContain("The Export menu was not there.");
  expect(host.textContent).not.toMatch(/helper-one|run-1|E_MENU/);
  await act(async () => [...host.querySelectorAll("button")].find((b) => b.textContent === "Full log")!.click());
  for (const kept of ["helper-one", "run-1", "E_MENU", "from_next_month"]) expect(host.textContent).toContain(kept);
});

it("shows what a tool was given as words, not JSON", () => {
  expect(inWords([{ app: "Numbers", goal: "Export" }, { app: "Mail" }])).toBe("app: Numbers, goal: Export\napp: Mail");
  expect(inWords(["a", "b"])).toBe("a, b");
  expect(inWords({ due_at: null, n: 0, deep: { er: { x: 1 } } })).toBe('due at: none, n: 0, deep: er: {"x":1}');
});
