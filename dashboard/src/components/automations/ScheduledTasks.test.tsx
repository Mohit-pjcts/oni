// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ScheduledTask } from "@/api";
import { ScheduledTasks } from "./ScheduledTasks";

/** Noon tomorrow: "in 25 hours" is the day after tomorrow for an hour every evening. */
const tomorrow = () => new Date().setHours(36, 0, 0, 0) / 1000;

const task = (id: string, extra: Partial<ScheduledTask> = {}): ScheduledTask => ({
  id, prompt: `task ${id}`, run_at: tomorrow(), repeat: "", space: null, status: "pending", last_run: null, last_status: null, note: "", held: null, ...extra });
let host: HTMLDivElement, root: Root, calls: string[];
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  calls = [];
  host = document.body.appendChild(document.createElement("div")); root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); });

async function show(data: { pending?: ScheduledTask[]; running?: ScheduledTask[]; past?: ScheduledTask[] }) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => { calls.push(`${init?.method ?? "GET"} ${new URL(url).pathname}`); return Response.json({ pending: [], running: [], past: [], ...data }); }));
  await act(async () => root.render(<ScheduledTasks />));
}
const row = (text: string) => [...host.querySelectorAll<HTMLElement>("[data-testid=scheduled-task]")].find((r) => r.textContent!.includes(text))!;
const button = (within: ParentNode, name: string) => [...within.querySelectorAll("button")].find((b) => b.textContent === name);

it("says why a due task waits, how the last run went and what became of past ones", async () => {
  await show({
    pending: [task("a", { held: "Claude could not run" }), task("b", { repeat: "weekdays", space: "Pottery", last_status: "failed", note: "the inbox did not answer" })],
    past: [task("c", { status: "missed", note: "34 min late: Oni was not running" }), task("d", { status: "cancelled", note: "Mohit stopped it" })],
  });
  expect(row("task a").textContent).toContain("Due, but waiting: Claude could not run");
  expect(row("task b").textContent).toContain("On weekdays, in Pottery");
  expect(row("task b").textContent).toContain("Last time it failed: the inbox did not answer");
  expect(row("task c").textContent).toContain("Missed");
  expect(row("task d").textContent).toContain("You stopped it");
  expect(button(row("task c"), "Cancel")).toBeUndefined();
});

it("asks before it cancels, and Keep it changes nothing", async () => {
  await show({ pending: [task("a", { repeat: "daily" })] });
  await act(async () => button(host, "Cancel")!.click());
  expect(host.querySelector("dialog")?.textContent).toContain("won't run again. The next time would have been tomorrow");
  await act(async () => button(host, "Keep it")!.click());
  expect(calls.filter((c) => c.startsWith("DELETE"))).toEqual([]);
  await act(async () => button(host, "Cancel")!.click());
  await act(async () => button(host, "Cancel task")!.click());
  expect(calls.filter((c) => c.startsWith("DELETE"))).toEqual(["DELETE /tasks/a"]);
  expect(host.querySelector("dialog")).toBeNull();
});

it("offers to end only the repetition of a task that is running", async () => {
  await show({ running: [task("once", { status: "running" }), task("weekly", { status: "running", repeat: "weekly" })] });
  expect(button(row("task once"), "Cancel")).toBeUndefined();
  await act(async () => button(row("task weekly"), "Cancel")!.click());
  expect(host.querySelector("dialog")?.textContent).toContain("finishes this run and does not come back");
});
