import { describe, expect, it } from "vitest";
import { line, say, settled, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

describe("the conversation", () => {
  it("shows a message at once, streams the answer word by word and then leaves one reply", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    const before = await page.getByTestId("reply").count();
    // Hold the request back: the message must be on the page before Oni has answered it.
    let release = () => {};
    await page.route("**/stream", async (route) => { if (route.request().method() === "POST") await new Promise<void>((r) => { release = r; }); await route.continue(); });
    await say(page, "Where did I put the tide table?");
    await expect.poll(() => page.getByTestId("sending-line").textContent()).toContain("Where did I put the tide table?");
    release();
    const lengths: number[] = [];
    await page.locator(".prose.is-writing").first().waitFor();
    while (await page.locator(".prose.is-writing").count()) { lengths.push((await page.locator(".prose.is-writing").first().textContent().catch(() => ""))?.length ?? 0); await page.waitForTimeout(80); }
    expect(new Set(lengths).size).toBeGreaterThan(3);  // it grew, in several looks
    await expect.poll(() => page.getByTestId("reply").count()).toBe(before + 1);
    expect(await page.getByTestId("sending-line").count()).toBe(0);
    expect(await line(page, "Where did I put the tide table?").count()).toBe(1);
    expect(errors).toEqual([]);
    await page.context().close();
  });

  it("asks before it sends a message, and does what you answer", async () => {
    const { page } = await visit(chrome(), stack().url);
    for (const [button, outcome] of [["Don't send", /declined|didn't|not sent|won't|haven't/i], ["Send", /sent/i]] as const) {
      await say(page, "text the crew that I'm on my way");
      const gate = page.getByTestId("inline-approval").getByTestId("interrupt-gate");
      await gate.waitFor();
      expect(await gate.textContent()).toContain("Ines Duarte");  // a number alone does not say who will read it
      await gate.getByRole("button", { name: new RegExp(`^${button}`) }).click();
      await gate.waitFor({ state: "detached" });
      await expect.poll(() => settled(page).textContent(), { timeout: 15_000 }).toMatch(outcome);
      await expect.poll(() => page.locator(".turn-status").count(), { timeout: 15_000 }).toBe(0);
    }
    await page.context().close();
  });

  it("keeps a question in reach on every other page", async () => {
    const { page } = await visit(chrome(), stack().url);
    await say(page, "text the crew that I'm late");
    await page.getByTestId("inline-approval").waitFor();
    await page.getByTestId("nav-rail-board").click();
    await page.getByTestId("foreign-approvals").getByRole("button", { name: "Look at it" }).click();
    const dialog = page.getByTestId("approvals");
    await dialog.getByRole("button", { name: /^Don't send/ }).click();
    await dialog.waitFor({ state: "detached" });
    await expect.poll(() => page.getByTestId("foreign-approvals").count()).toBe(0);
    await page.context().close();
  });
});
