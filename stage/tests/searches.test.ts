// Learning how a site is searched by address (src/searches.ts): from which addresses, what is kept, and when it is dropped.
import { afterEach, expect, test } from "bun:test";
import { mkdtempSync, readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { siteGoal, siteSearch } from "../src/compile.ts";
import { pattern, Searches, useSearches } from "../src/searches.ts";

afterEach(() => useSearches(undefined));
const lamp = siteGoal("On https://www.ikea.com.hk/en search for \"desk lamp\" and report the first product")!;

test("a goal's site, with its path, and its words", () => {
  expect(lamp).toEqual({ host: "www.ikea.com.hk", path: "/en", words: "desk lamp" });
  expect(siteGoal("search shop.test for red shoes")).toEqual({ host: "shop.test", path: "", words: "red shoes" });
  expect(siteGoal("On shop.test open my orders")).toBeUndefined();
});

test("only an address of that site that holds the words as a search counts, and nothing else of it is kept", () => {
  expect(pattern("ikea.com.hk/en/products?session=abc&q=desk+lamp&user=7", lamp)).toBe("https://www.ikea.com.hk/en/products?q={words}");
  expect(pattern("https://www.ikea.com.hk/en/search/desk%20lamp", lamp)).toBe("https://www.ikea.com.hk/en/search/{words}");
  expect(pattern("www.ikea.com.hk/en/restaurants?whatwhere=desk%20lamp", lamp)).toBe("https://www.ikea.com.hk/en/restaurants?whatwhere={words}"); // OpenRice's name for it
  for (const a of ["https://other.test/?q=desk+lamp", "https://www.ikea.com.hk/en?q=desk", "https://www.ikea.com.hk/en?back=desk+lamp", "https://www.ikea.com.hk/en/desk%20lamp", "", "no address"])
    expect(pattern(a, lamp)).toBeUndefined();
  expect(pattern("https://mail.site.test/?q=desk+lamp", { ...lamp, host: "mail.site.test" })).toBeUndefined();
});

test("learned once, used for other words after a restart, dropped after a failure", () => {
  const file = join(mkdtempSync(join(tmpdir(), "searches-")), "searches.json"), first = new Searches(file);
  first.learn(lamp, ["ikea.com.hk/en", "ikea.com.hk/en/products?q=desk+lamp"]);
  expect(readFileSync(file, "utf8")).not.toContain("lamp");
  expect(statSync(file).mode & 0o077).toBe(0);
  const goal = "On https://www.ikea.com.hk/en search for \"blue & white mug\" and report its price";
  expect(siteSearch(goal)).toBeUndefined(); // nothing is used unless Stage set it up
  const later = new Searches(file);
  useSearches(later);
  expect(siteSearch(goal)).toBe("https://www.ikea.com.hk/en/products?q=blue%20%26%20white%20mug");
  expect(siteSearch("On https://www.ikea.com.hk/zh search for \"mug\"")).toBeUndefined(); // another part of the site
  later.forget(lamp);
  expect(siteSearch(goal)).toBeUndefined();
});
