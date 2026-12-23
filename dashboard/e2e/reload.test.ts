import { describe, expect, it } from "vitest";
import { box, line, say, settled, turn, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

describe("the conversation later on", () => {
  it("switches Space without emptying the page, and remembers which one", async () => {
    const { page } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    await page.keyboard.press("Meta+k");
    await page.getByRole("combobox").fill("kelpie");
    await page.getByRole("option", { name: /kelpie/i }).first().waitFor(); // Enter takes what is listed by then
    await page.keyboard.press("Enter");
    await expect.poll(() => page.locator("[data-testid=tab-Kelpie] [aria-selected=true]").count()).toBe(1);
    await expect.poll(() => page.locator(".space-chip").allTextContents().then((all) => all.length > 0 && all.slice(0, -1).every((t) => t === "Kelpie"))).toBe(true);
    // Back to All: what was there is there again in the same frame, not after a request.
    await page.route("**/stream?*", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); });
    await page.locator("[data-testid=tab-all] button").click();
    expect(await page.getByTestId("user-line").count()).toBeGreaterThan(1);
    await page.locator("[data-testid=tab-Kelpie] button").click();
    await page.reload();
    await expect.poll(() => page.locator("[data-testid=tab-Kelpie] [aria-selected=true]").count()).toBe(1);
    await page.context().close();
  });

  it("carries on through a reload in the middle of an answer, once", async () => {
    const { page } = await visit(chrome(), stack().url);
    await say(page, "a long one about the harbour, reload test");
    await turn(page).getByTestId("tool-line").first().waitFor();
    await page.reload();
    const mine = line(page, "a long one about the harbour, reload test");
    await mine.waitFor();
    await turn(page).getByTestId("tool-line").first().waitFor();  // what it had already done is still there
    await page.getByRole("button", { name: "Stop", exact: true }).first().click();
    await turn(page).getByTestId("ended").waitFor();
    expect(await mine.count()).toBe(1);
    await page.reload();
    await mine.waitFor();
    await expect.poll(() => turn(page).getByTestId("ended").textContent()).toContain("You stopped this");
    await page.context().close();
  });

  it("still says after a reload that a message failed", async () => {
    const { page } = await visit(chrome(), stack().url);
    await say(page, "please fail this one");
    await turn(page).getByTestId("ended").waitFor();
    await page.reload();
    await line(page, "please fail this one").waitFor();
    await expect.poll(() => turn(page).getByTestId("ended").textContent()).toContain("This didn't finish");
    await page.context().close();
  });

  it("keeps a draft through other pages and a reload", async () => {
    const { page } = await visit(chrome(), stack().url);
    await box(page).fill("half a thought");
    await page.getByTestId("nav-rail-journal").click();
    await page.getByTestId("nav-rail-chat").click();
    expect(await box(page).inputValue()).toBe("half a thought");
    await page.reload();
    expect(await box(page).inputValue()).toBe("half a thought");
    await page.context().close();
  });
});
