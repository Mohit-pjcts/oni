// Browser windows read by the fast lane: the same elements, names and text that Cua gives (offline).
import { expect, test } from "bun:test";
import { fromFastRead, matchSeen, titled } from "../src/driver.ts";
import { requestLine, type FastRow } from "../src/fastlane.ts";
import { screenFromMarkdown } from "../src/perceive.ts";
import { controlFor, outline, searchDone } from "../src/pilot.ts";
import { frontName } from "../src/savedialog.ts";

const row = (r: string, d: number, p: number | undefined, more: Partial<FastRow> = {}): FastRow => ({ r, d, p, a: ["AXPress"], f: [0, 0, 10, 10], ...more });
const page: FastRow[] = [
  row("AXWindow", 0, undefined, { t: "Orders - Brave" }),
  row("AXButton", 1, 0, { t: "Back", n: "Back", x: true }),
  row("AXWebArea", 1, 0, { t: "Orders" }),
  row("AXStaticText", 2, 2, { v: "3 orders" }),
  row("AXTextField", 2, 2, { t: "Name:", h: "Your name" }),
  row("AXTextField", 2, 2, { n: "smart search field", v: "example.com" }),
  row("AXLink", 2, 2, { t: "Next", f: undefined }),
  row("AXStaticText", 2, 2, { v: "Total", x: true, a: [] }),
];

test("a window the helper read has Cua's names, values and tree; what can't be used is only text", () => {
  const { elements, markdown } = fromFastRead({ snap: 7, elements: page, truncated: false, ms: 1 });
  expect(elements.map((e) => e.role)).toEqual(["AXWindow", "AXWebArea", "AXStaticText", "AXTextField", "AXTextField", "AXLink"]);
  expect(elements[2]).toMatchObject({ index: 3, parent: 2, token: "fast:7:3", label: "3 orders", value: "3 orders" });
  expect(elements[3]).toMatchObject({ label: "Name:", value: "Your name" }); // an empty field shows its prompt, as with Cua
  expect(elements[4]).toMatchObject({ label: "smart search field", value: "example.com", frame: { x: 0, y: 0, w: 10, h: 10 } });
  expect(elements[5]!.frame).toBeUndefined();
  expect(screenFromMarkdown(markdown)).toEqual(["3 orders", "example.com", "Total"]);
});

test("the same element on a read by Cua: by role, name and place, never a guess", () => {
  const at = (token: string, y: number | undefined, label = "about") => ({ index: 0, depth: 0, token, role: "AXLink", label, actions: [], ...(y === undefined ? {} : { frame: { x: 5, y, w: 9, h: 9 } }) });
  const els = [at("a", 10), at("b", 50), at("c", 51, "other")];
  expect(matchSeen(els, { role: "AXLink", label: "about", frame: { x: 5, y: 51, w: 9, h: 9 } })?.token).toBe("b");
  expect(matchSeen(els, { role: "AXLink", label: "about", frame: { x: 5, y: 90, w: 9, h: 9 } })).toBeUndefined(); // the page moved
  expect(matchSeen(els, { role: "AXButton", label: "about", frame: { x: 5, y: 50, w: 9, h: 9 } })).toBeUndefined();
  expect(matchSeen([at("a", undefined), at("b", undefined)], { role: "AXLink", label: "about", nth: 1 })?.token).toBe("b");
  expect(matchSeen([at("a", undefined), at("b", undefined)], { role: "AXLink", label: "about" })).toBeUndefined();
});

test("a request can name the very element that was read", () => {
  const t = { pid: 1, frame: { x: 0, y: 0, w: 0, h: 0 }, role: "AXLink", label: "", windowId: 9 };
  expect(requestLine(1, "press", { ...t, snap: 7, ref: 6 })).toMatchObject({ snap: 7, ref: 6 });
  expect(requestLine(1, "press", t)).not.toHaveProperty("snap");
});

test("a browser window is called by the page it shows now, without the browser's own name", () => {
  const w = { pid: 1, windowId: 9, app: "Brave Browser", title: "Before" };
  const of = (label?: string) => titled(w, [{ index: 0, depth: 0, role: "AXWindow", label, actions: [] }]).title;
  expect(of("Orders - Brave")).toBe("Orders");
  expect(of("Orders - Google Chrome - Work")).toBe("Orders");
  expect(of("Lion Rock - Wikipedia")).toBe("Lion Rock - Wikipedia");
  expect(of(undefined)).toBe("Before");
});

test("opening a site's search address counts as having searched", () => {
  expect(searchDone("https://en.wikipedia.org/w/index.php?search=Lion%20Rock")).toContain('typed "Lion Rock"');
  expect(searchDone("https://en.wikipedia.org/wiki/Lion_Rock")).toBe("");
  expect(searchDone("https://example.com/?q=x")).toBe("");
  expect(searchDone("not an address")).toBe("");
});

test("the front app's name is read in both forms macOS prints it", () => {
  expect(frontName('"LSDisplayName"="Finder"\n')).toBe("Finder");
  expect(frontName('"Brave Browser" ASN:0x0-0x3576573: (in front) \n    bundleID=[ NULL ] ')).toBe("Brave Browser");
  expect(frontName("")).toBeUndefined();
});

test("controls with the same name say which one they are; the name the plan uses stays the plain one", () => {
  const link = (i: number, label: string) => ({ index: i, parent: 0, depth: 1, token: `t${i}`, role: "AXLink", label, actions: ["AXPress"], frame: { x: 0, y: i * 20, w: 50, h: 10 } });
  const o = { agent: "Mint-3" as const, window: { pid: 1, windowId: 9, app: "Safari", title: "Q" }, truncated: false, ms: 1,
    elements: [{ index: 0, depth: 0, role: "AXWindow", label: "Q", actions: [] }, link(1, "(about)"), link(2, "Next"), link(3, "(about)")] };
  const seen = outline(o, "open the author of the second quote");
  expect(seen.text).toBe('[1] link "(about)" (the 1st one)\n[2] link "Next"\n[3] link "(about)" (the 2nd one)');
  expect(controlFor({ do: "click", ref: 3, name: "(about) (the 2nd one)" }, seen.refs, seen.names)).toBe(3);
  expect(seen.names.get(3)).toBe("(about)");
});

test("a page's search box of several lines is a search field; a message box or a note is not", () => {
  const row = (r: string, t: string, p: number | undefined, d: number) => ({ r, t, p, d, a: [] }) as unknown as FastRow;
  const { elements } = fromFastRead({ snap: 1, truncated: false, ms: 1, elements: [
    row("AXWindow", "Page", undefined, 0), row("AXTextArea", "Search notes", 0, 1), row("AXWebArea", "Page", 0, 1),
    row("AXTextArea", "Search with DuckDuckGo", 2, 2), row("AXTextArea", "Search or type a message", 2, 2), row("AXTextArea", "Your review", 2, 2), row("AXIncrementor", "Amount", 2, 2),
  ] });
  expect(elements.map((e) => e.role)).toEqual(["AXWindow", "AXTextArea", "AXWebArea", "AXSearchField", "AXTextArea", "AXTextArea", "AXTextField"]);
  expect(elements[3]!.native).toBe("AXTextArea");
});
