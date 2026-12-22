import { describe, expect, it } from "vitest";
import { line, say, settled, startStack, useChrome, visit } from "./stack";

const { chrome } = useChrome();

describe("when something is wrong", () => {
  it("says calmly that Claude is signed out, and shows a page's own error as an error", async () => {
    const down = await startStack("error");
    try {
      const { page } = await visit(chrome(), down.url);
      await expect.poll(() => page.locator(".notices").textContent()).toContain("Claude's login has expired");
      await page.getByTestId("nav-rail-cost").click();
      await page.getByTestId("cost-panel").getByText("Can't be read right now.").first().waitFor();
      await page.context().close();
    } finally { await down.stop(); }
  });

  it("keeps an unsent message while Oni is gone, and recovers by itself", async () => {
    let own = await startStack();
    const { page } = await visit(chrome(), own.url);
    try {
      await settled(page).waitFor();
      const seen = await page.getByTestId("user-line").count();
      await own.stop();
      await say(page, "are you there");
      const unsent = page.getByTestId("sending-line");
      await unsent.getByRole("button", { name: "Send again" }).waitFor();
      await expect.poll(() => page.locator(".notices").textContent(), { timeout: 20_000 }).toContain("Oni isn't answering");
      expect(await page.getByTestId("user-line").count()).toBe(seen);  // an outage never looks like an empty conversation
      await page.getByTestId("nav-rail-board").click();
      await page.getByTestId("page-board").getByRole("alert").waitFor();
      own = await startStack("normal", own.port);
      await expect.poll(() => page.getByTestId("page-board").getByRole("alert").count(), { timeout: 20_000 }).toBe(0);
      await page.getByTestId("nav-rail-chat").click();
      await expect.poll(() => page.locator(".notices").textContent(), { timeout: 20_000 }).not.toContain("isn't answering");
      await unsent.getByRole("button", { name: "Send again" }).click();
      await expect.poll(() => line(page, "are you there").count(), { timeout: 20_000 }).toBe(1);
      expect(await unsent.count()).toBe(0);
    } finally { await page.context().close(); await own.stop(); }
  });
});
