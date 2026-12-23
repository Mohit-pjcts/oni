// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { OniApi, OniEvent, StageGlance } from "@/api";
import type { LiveBus } from "@/live";
import { RESULT_STAYS_MS, StageStrip } from "./StageStrip";

const idle: StageGlance = { phase: "idle", words: null, run_id: null, tasks: [], steps: [] };
const task = { app: "Safari", status: "running", goal: "find the tide table", now: null, answer: null };
const acting: StageGlance = { ...idle, phase: "acting", run_id: "run-1", words: "find the tide", tasks: [task], steps: ['open "Tides"', 'click "Saturday"'] };
const done: StageGlance = { ...acting, phase: "done", words: null, tasks: [{ ...task, status: "done", answer: "High water is at 14:20." }] };

let host: HTMLElement, root: Root, tell: (g: StageGlance) => void;
const stopStage = vi.fn();
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers();
  stopStage.mockReset().mockResolvedValue({ stopped: true });
  let listener: (e: OniEvent) => void = () => undefined;
  const bus = { subscribe: (fn: typeof listener) => { listener = fn; return () => undefined; } } as unknown as LiveBus;
  tell = (g) => act(() => listener({ type: "stage", data: g, ts: 0 }));
  host = document.createElement("div"); root = createRoot(host);
  act(() => root.render(<StageStrip api={{ stopStage } as unknown as OniApi} bus={bus} />));
});
afterEach(() => { act(() => root.unmount()); vi.useRealTimers(); vi.unstubAllGlobals(); });
const button = (name: string) => [...host.querySelectorAll("button")].find((b) => (b.getAttribute("aria-label") ?? b.textContent) === name);

it("shows nothing while Stage is off or idle, nor a result from before the page was opened", () => {
  for (const g of [{ ...idle, phase: "off" as const }, idle, done]) { tell(g); expect(host.textContent).toBe(""); }
});

it("follows the words, the app and the steps, then the answer, which leaves by itself", () => {
  tell({ ...idle, phase: "listening", words: "find the" });
  expect(host.textContent).toBe("Listeningfind the");
  tell(acting);
  expect(host.querySelector('[role="status"]')?.textContent).toBe("Working in Safari");
  expect(host.querySelector('[aria-current="step"]')?.textContent).toBe('click "Saturday"');
  tell(done);
  expect(host.textContent).toContain("High water is at 14:20.");
  expect(button("Stop")).toBeUndefined();
  act(() => { vi.advanceTimersByTime(RESULT_STAYS_MS); });
  expect(host.textContent).toBe("");
});

it("keeps showing new work that starts before the last result has left", () => {
  tell(acting); tell(done); tell({ ...acting, run_id: "run-2" });
  act(() => { vi.advanceTimersByTime(RESULT_STAYS_MS * 2); });
  expect(host.textContent).toContain("Working in Safari");
});

it("gives the next run a Stop that can be pressed, even when it follows at once", async () => {
  tell(acting);
  await act(async () => { button("Stop")!.click(); });
  expect(button("Stop")!.disabled).toBe(true);
  tell({ ...acting, run_id: "run-2" });
  expect(button("Stop")!.disabled).toBe(false);
});

it("stops Stage, and says so when it could not", async () => {
  tell(acting);
  stopStage.mockRejectedValueOnce(new Error("502"));
  await act(async () => { button("Stop")!.click(); });
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("Stage didn't answer");
  await act(async () => { button("Stop")!.click(); });
  expect(host.querySelector('[role="alert"]')).toBeNull();
  tell({ ...acting, phase: "stopped" });
  expect(host.textContent).toContain("Stopped in Safari");
});
