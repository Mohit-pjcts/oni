import { afterEach, describe, expect, it, vi } from "vitest";
import { place } from "@/components/board/useBoardDrag";
import { rank, type Command } from "@/components/shell/Palette";
import { plainError } from "@/components/ui/State";
import { oni } from "./api";
import type { BoardTask } from "./api";
import { dayTime, relativeTime } from "./relativeTime";
import { actionFor, type ShortcutActions } from "./shortcuts";

afterEach(() => vi.unstubAllGlobals());

describe("the palette", () => {
  const command = (label: string, words = ""): Command => ({ id: label, label, words, group: "", icon: (() => null) as unknown as Command["icon"], run: () => undefined });
  const all = [command("Calendar"), command("Open the city", "vault notes"), command("Night Radio"), command("Cost")];
  const find = (q: string) => rank(all, q).map((c) => c.label);

  it("puts the start of a name first, then any word, then letters in order", () => {
    expect(find("c")).toEqual(["Calendar", "Cost", "Open the city"]);
    expect(find("radio")).toEqual(["Night Radio"]);
    expect(find("vault")).toEqual(["Open the city"]);
    expect(find("clnd")).toEqual(["Calendar"]);
    expect(find("zzz")).toEqual([]);
    expect(find(" ")).toHaveLength(4);
  });
});

describe("single keys", () => {
  const press = (key: string, extra: object = {}, single = true, busy = false) => {
    const calls: string[] = [], actions = new Proxy({}, { get: (_, name) => (x?: string) => calls.push(x ? `${String(name)} ${x}` : String(name)) }) as ShortcutActions;
    vi.stubGlobal("HTMLElement", class {});
    actionFor({ key, metaKey: false, ctrlKey: false, altKey: false, target: null, ...extra }, single, busy)?.(actions);
    return calls;
  };

  it("go places, and leave the browser's own keys alone", () => {
    expect(press("3")).toEqual(["go board"]);
    expect(press("?")).toEqual(["help"]);
    expect(press("r", { metaKey: true })).toEqual([]);  // reload stays reload
    expect(press("9")).toEqual([]);
  });

  it("rest in a dialog or when switched off, but the palette always opens", () => {
    expect(press("3", {}, true, true)).toEqual([]);
    expect(press("3", {}, false)).toEqual([]);
    expect(press("k", { metaKey: true }, false, true)).toEqual(["palette"]);
  });
});

it("puts a dropped task before the one it was dropped on, in any column", () => {
  const task = (id: string, column: string) => ({ id, column }) as unknown as BoardTask;
  const items = [task("a", "todo"), task("b", "done"), task("c", "done")];
  const order = (t: BoardTask[]) => t.map((x) => `${x.id}:${x.column}`);
  expect(order(place(items, "a", { column: "done", index: 1 }))).toEqual(["b:done", "a:done", "c:done"]);
  expect(order(place(items, "a", { column: "done", index: 9 }))).toEqual(["b:done", "c:done", "a:done"]);
  expect(place(items, "gone", { column: "done", index: 0 })).toBe(items);
});

it("says when something happened the way a person would", () => {
  const now = new Date("2026-11-20T15:00:00");
  expect(relativeTime("2026-11-20T14:59:30", now.getTime())).toBe("just now");
  expect(relativeTime(now.getTime() / 1000 - 3600, now.getTime())).toBe("1 hour ago");
  expect(relativeTime("not a date")).toBe("not a date");
  expect(dayTime("2026-11-20T08:00:00", now)).toBe("Today, 08:00");
  expect(dayTime("2026-11-19T08:00:00", now)).toBe("Yesterday, 08:00");
  expect(dayTime("2026-11-17T08:00:00", now)).toBe("Tuesday, 08:00");
  expect(dayTime("2025-03-03T08:00:00", now)).toBe("3 March 2025, 08:00");
  expect(dayTime("2026-11-21T08:00:00", now)).toBe("Tomorrow, 08:00");
  expect(dayTime("2026-11-24T08:00:00", now)).toBe("Tuesday, 08:00");
  expect(dayTime("2026-12-24T08:00:00", now)).toBe("24 December, 08:00");
});

describe("an error", () => {
  it("is put in words, except what the backend already did", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({ detail: "pick an hour from 0 to 23" }, { status: 422 })));
    await expect(oni.automations()).rejects.toThrow("pick an hour from 0 to 23");
    expect(plainError("Failed to fetch")).toContain("isn't answering");
    expect(plainError("GET /board -> 500")).toContain("restart it on the Mac");
    expect(plainError("pick an hour from 0 to 23")).toBe("pick an hour from 0 to 23");
  });
});
