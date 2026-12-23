// What worked before (src/routes.ts): when a job done earlier may be done again without asking the model, and when not.
import { beforeEach, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { AxElement } from "../src/contracts.ts";
import { evidenceShown } from "../src/pilot.ts";
import { Routes, template } from "../src/routes.ts";

let file = "", routes: Routes;
beforeEach(() => { file = join(mkdtempSync(join(tmpdir(), "routes-")), "routes.json"); routes = new Routes(file); });

/** a browser window on this site, with these controls ("AXLink:Travel") */
function screen(host: string, ...controls: string[]) {
  const els = [{ index: 0, depth: 1, role: "AXTextField", label: "smart search field", value: `https://${host}/`, actions: [] }] as unknown as AxElement[];
  const refs = new Map<number, AxElement>(), names = new Map<number, string>();
  controls.forEach((c, i) => {
    const [role, label] = c.split(":") as [string, string];
    const e = { index: i + 1, depth: 2, role, label, token: `t${i}`, actions: ["AXPress"] } as unknown as AxElement;
    els.push(e); refs.set(i + 1, e); names.set(i + 1, label);
  });
  return { els, seen: { refs, names } };
}
type Screen = ReturnType<typeof screen>;
const BOOKS = "books.test";
/** the model does the job: these steps on these screens, and it worked */
function learn(goal: string, looks: [Screen, any[]][], app = "Safari") {
  const t = routes.start(app, goal)!;
  for (const [s, steps] of looks) t.did(steps, s.els, s.seen);
  t.worked(true);
}
const ask = (goal: string, s: Screen, app = "Safari") => routes.start(app, goal)!.next(s.els, s.seen);

test("a goal is kept without its quoted words and numbers", () => {
  expect(template("Open the book 'Sharp Objects' and tell me its price.")).toEqual({ goal: "open the book {0} and tell me its price", values: ["Sharp Objects"] });
  expect(template("Compute 128 times 37")).toEqual({ goal: "compute {0} times {1}", values: ["128", "37"] });
  expect(template("don't open the user's file").values).toEqual([]);
});

test("the same kind of goal is done again with today's values, also after a restart", () => {
  learn("Open the book 'Sharp Objects' and tell me its price", [[screen(BOOKS, "AXLink:Home", "AXLink:Sharp Objects"), [{ do: "click", ref: 2, name: "Sharp Objects" }]]]);
  expect(readFileSync(file, "utf8")).not.toContain("Sharp");
  expect(statSync(file).mode & 0o077).toBe(0);
  routes = new Routes(file);
  expect(ask("Open the book 'Soumission' and tell me its price", screen(BOOKS, "AXLink:Soumission", "AXLink:Home"))).toEqual([{ do: "click", ref: 1, name: "Soumission" }]);
  expect(ask("Open the book 'Soumission' and tell me its price", screen("other.test", "AXLink:Soumission"))).toBeUndefined();
  expect(ask("Open the book 'Soumission' and tell me its price", screen(BOOKS, "AXLink:Soumission"), "Brave Browser")).toBeUndefined();
});

test("a control that is missing, of another kind, or there more often than before is left to the model", () => {
  const goal = "Open the Travel category";
  learn(goal, [[screen(BOOKS, "AXLink:Travel"), [{ do: "click", ref: 1, name: "Travel" }]]]);
  for (const now of [["AXLink:Poetry"], ["AXButton:Travel"], ["AXLink:Travel", "AXLink:Travel"]]) {
    learn(goal, [[screen(BOOKS, "AXLink:Travel"), [{ do: "click", ref: 1, name: "Travel" }]]]);
    expect(ask(goal, screen(BOOKS, ...now))).toBeUndefined();
  }
});

test("a plan that misses twice is forgotten", () => {
  const goal = "Open the Travel category", then = screen(BOOKS, "AXLink:Travel"), now = screen(BOOKS, "AXLink:Trips");
  learn(goal, [[then, [{ do: "click", ref: 1, name: "Travel" }]]]);
  ask(goal, now); ask(goal, now);
  expect(ask(goal, then)).toBeUndefined();
});

test("what is not named in the goal needs two times the same, and what changes by the day is never replayed", () => {
  const page = screen(BOOKS, "AXLink:Ask HN", "AXLink:A title of today"), step = [{ do: "click", ref: 1, name: "Ask HN" }];
  learn("Show me the questions", [[page, step]]);
  expect(ask("Show me the questions", page)).toBeUndefined();
  learn("Show me the questions", [[page, step]]);
  expect(ask("Show me the questions", page)).toHaveLength(1);
  for (let i = 0; i < 3; i++) learn("Open the first post", [[page, [{ do: "click", ref: 2, name: "A title of today" }]]]);
  expect(ask("Open the first post", page)).toBeUndefined();
  expect(routes.start("Safari", "Open the first post there")!.hint(page.els)).not.toContain("today");
});

test("nothing that sends, buys or deletes is replayed, words the model made up are not kept, and passwords are not looked at", () => {
  const page = screen(BOOKS, "AXButton:Delete", "AXTextArea:Notes");
  for (let i = 0; i < 3; i++) learn("Press Delete", [[page, [{ do: "click", ref: 1, name: "Delete" }]]]);
  expect(ask("Press Delete", page)).toBeUndefined();
  for (let i = 0; i < 3; i++) learn("Write a packing list", [[page, [{ do: "type", ref: 2, name: "Notes", text: "socks and a torch" }]]]);
  expect(ask("Write a packing list", page)).toBeUndefined();
  expect(readFileSync(file, "utf8")).not.toContain("socks");
  expect(routes.start("Safari", "Type my password 'x1' in the box")).toBeUndefined();
});

test("later screens follow in order, and after the first one that does not fit the model has the rest", () => {
  const goal = "Open the Travel category, then the About page";
  const one = screen(BOOKS, "AXLink:Travel"), two = screen(BOOKS, "AXLink:About");
  const looks: [Screen, any[]][] = [[one, [{ do: "click", ref: 1, name: "Travel" }]], [two, [{ do: "click", ref: 1, name: "About" }]]];
  learn(goal, looks);
  const t = routes.start("Safari", goal)!;
  const first = t.next(one.els, one.seen)!;
  t.did(first, one.els, one.seen);
  expect(t.next(two.els, two.seen)).toEqual([{ do: "click", ref: 1, name: "About" }]);
  const u = routes.start("Safari", goal)!;
  u.did(u.next(one.els, one.seen)!, one.els, one.seen);
  expect(u.next(one.els, one.seen)).toBeUndefined();
  u.did([{ do: "click", ref: 1, name: "Travel" }], one.els, one.seen);
  expect(u.next(two.els, two.seen)).toBeUndefined();
});

test("a job with a failed step is not kept; a similar goal gets a hint without the old values", () => {
  const page = screen(BOOKS, "AXLink:Sharp Objects");
  const t = routes.start("Safari", "Open the book 'Sharp Objects' and tell me its price")!;
  t.did([{ do: "click", ref: 1, name: "Sharp Objects" }], page.els, page.seen);
  t.worked(false);
  expect(ask("Open the book 'Sharp Objects' and tell me its price", page)).toBeUndefined();
  learn("Open the book 'Sharp Objects' and tell me its price", [[page, [{ do: "click", ref: 1, name: "Sharp Objects" }]]]);
  const hint = routes.start("Safari", "Open the book 'Emma' and tell me its rating")!.hint(page.els);
  expect(hint).toContain("click '{0}'"); expect(hint).not.toContain("Sharp");
  expect(routes.start("Safari", "Play some music")!.hint(page.els)).toBeUndefined();
});

test("a sum is pressed again with today's numbers", () => {
  const calc = screen("", "AXButton:1");
  learn("Compute 128 times 37", [[calc, [{ do: "compute", text: "128*37" }]]], "Calculator");
  expect(ask("Compute 41 times 6", calc, "Calculator")).toEqual([{ do: "compute", text: "41*6" }]);
});

test("a proof is judged by what it quotes, not by the words around the quote", () => {
  expect(evidenceShown('"Travel 11 results." shown on the Travel category page', "Books # Travel 11 results. Warning!")).toBe(true);
  expect(evidenceShown('"Poetry 19 results." shown on the Travel category page', "Travel category page 11 shown")).toBe(false);
  expect(evidenceShown('the "Travel" heading at the very top', "Travel 11 results")).toBe(false);
});

test("after a step from memory that failed, the steps after it are not done either", () => {
  const form = screen("forms.test", "AXPopUpButton:Author", "AXButton:Search"), goal = "choose the author 'Ada' and search";
  learn(goal, [[form, [{ do: "choose", ref: 1, name: "Author", text: "Ada" }]], [form, [{ do: "click", ref: 2, name: "Search" }]]]);
  const again = (left: boolean) => {
    const t = routes.start("Safari", goal)!, first = t.next(form.els, form.seen);
    expect(first).toEqual([{ do: "choose", ref: 1, name: "Author", text: "Ada" }]);
    t.did(first!, form.els, form.seen);
    if (left) t.leave();
    return t.next(form.els, form.seen);
  };
  expect(again(false)).toEqual([{ do: "click", ref: 2, name: "Search" }]);
  expect(again(true)).toBeUndefined();
});
