// Links opened by address where a click leaves a hidden page blank (src/links.ts).
import { expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { webPlan } from "../src/compile.ts";
import { BlankSites, linkAddress } from "../src/links.ts";
import { searchByAddress } from "../src/pilot.ts";

test("only a link that leads to another page is opened by its address", () => {
  const page = "https://books.example/index.html";
  expect(linkAddress({ label: "Travel", url: "https://books.example/travel", page })).toBe("https://books.example/travel");
  for (const x of [{ label: "Top", url: `${page}#top` }, { label: "Menu", url: "javascript:void(0)" }, { label: "Menu", url: "" }, { label: "Log out", url: "https://books.example/logout" }, { label: "Add to basket", url: "https://books.example/add/1" }])
    expect(linkAddress({ ...x, page })).toBeUndefined();
});

test("a site is remembered by its name, also after a restart", () => {
  const file = join(mkdtempSync(join(tmpdir(), "sites-")), "blank-sites.json");
  const s = new BlankSites(file);
  expect(s.has("books.example")).toBe(false);
  s.add("books.example"); s.add(undefined);
  expect(new BlankSites(file).has("books.example")).toBe(true);
});

test("a search on a named site starts at the address of that search", () => {
  const first = (g: string) => webPlan(g)?.[0]?.text;
  expect(first("On https://en.wikipedia.org search for Lion Rock and report its height")).toBe("https://en.wikipedia.org/w/index.php?search=Lion%20Rock");
  expect(first("Go to youtube.com and search for salt and pepper. Play nothing")).toBe("https://www.youtube.com/results?search_query=salt%20and%20pepper");
  expect(first('On https://github.com search for "the odin project" and open the first result')).toBe("https://github.com/search?q=the%20odin%20project");
  // these are a matter for the page: a site without such an address, and words that describe instead of name
  for (const g of ["On https://books.toscrape.com search for Travel", "On https://github.com search for the newest issue in my repositories"]) expect(first(g) ?? "").not.toContain("search?q=the%20newest");
  expect(first("On https://en.wikipedia.org search for the article of the day and report it")).not.toContain("en.wikipedia.org/w/index.php?search=the%20article%20of%20the%20day%20and");
});

test("a page too long for its address bar to be read is still known by the address just opened", () => {
  const steps = [{ do: "type" as const, name: "Search Wikipedia", text: "Lion Rock" }, { do: "press_enter" as const }];
  expect(searchByAddress(steps, [])).toEqual(steps);
  expect(searchByAddress(steps, [], undefined, "en.wikipedia.org")).toEqual([{ do: "open_url", text: "https://en.wikipedia.org/w/index.php?search=Lion%20Rock" }]);
});
