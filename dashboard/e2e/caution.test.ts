import type { Page } from "playwright-core";
import { describe, expect, it } from "vitest";
import { openSpace, say, settled, turn, useStack, visit } from "./stack";

const { chrome, stack } = useStack();
const spaces = async (url: string) => (await (await fetch(`${url}spaces`)).json() as { spaces: { id: string; tainted: string[] }[] }).spaces;
const caution = (page: Page) => page.getByTestId("taint-bar");

describe("a Space that read something from a stranger", () => {
  it("goes back to normal for this time, and is careful again the next", async () => {
    const { page } = await visit(chrome(), stack().url);
    await openSpace(page, "Kelpie");
    // Each is on the page for a third of a second, so the page itself keeps the list.
    await page.evaluate(() => {
      const w = window as unknown as { did: Set<string> };
      w.did = new Set();
      new MutationObserver(() => { const now = document.querySelector(".turn-status")?.textContent; if (now) w.did.add(now.replace(/Stop$/, "")); }).observe(document.body, { childList: true, subtree: true, characterData: true });
    });
    for (let round = 0; round < 2; round++) {
      await say(page, "look up slack water for Saturday");
      await caution(page).getByRole("button", { name: "Restore email permissions" }).click({ timeout: 20_000 });
      await caution(page).waitFor({ state: "detached" });
      await page.locator(".turn-status").waitFor({ state: "detached", timeout: 20_000 });
    }
    expect((await spaces(stack().url)).find((s) => s.id === "Kelpie")?.tainted).toEqual([]);
    const did = await page.evaluate(() => [...(window as unknown as { did: Set<string> }).did]);
    expect(did).toEqual(expect.arrayContaining(["Thinking", "Sending the researcher out", "Opening the form", "Adding to your calendar", "Writing"]));
    await page.context().close();
  });

  it("stays normal once you always trust the site", async () => {
    const { page } = await visit(chrome(), stack().url);
    await openSpace(page, "Lisbon Trip");
    const trusted = page.waitForRequest((r) => r.url().endsWith("/trusted"));
    await caution(page).getByRole("button", { name: "Always trust bookings.example.net" }).click();
    expect((await trusted).postDataJSON()).toEqual({ kind: "site", value: "bookings.example.net" });
    await caution(page).waitFor({ state: "detached" });
    await page.reload();
    await settled(page).waitFor();
    expect(await caution(page).count()).toBe(0);
    expect((await spaces(stack().url)).find((s) => s.id === "Lisbon Trip")?.tainted).toEqual([]);
    expect(await turn(page).count()).toBeGreaterThan(0);
    await page.context().close();
  });
});
