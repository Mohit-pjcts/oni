// Links opened by address where a click leaves a hidden page blank (src/links.ts).
import { expect, test } from "bun:test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BlankSites, linkAddress } from "../src/links.ts";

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
