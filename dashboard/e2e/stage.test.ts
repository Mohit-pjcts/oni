import { describe, expect, it } from "vitest";
import { useStack, visit } from "./stack";

const { chrome, stack } = useStack("stage");

describe("while Stage works on the screen", () => {
  it("shows the words, the steps and the answer, on any page, and keeps Stop in reach", async () => {
    for (const size of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
      const { page, errors } = await visit(chrome(), stack().url, size);
      const strip = page.getByTestId("stage-strip"), at = (phase: string) => page.locator(`[data-testid=stage-strip][data-phase=${phase}]`);
      await at("acting").waitFor();
      const stop = strip.getByRole("button", { name: "Stop" });
      const box = (await stop.boundingBox())!;
      expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(44);
      expect(box.x >= 0 && box.x + box.width <= size.width && box.y + box.height <= size.height).toBe(true);
      await stop.click({ trial: true });  // nothing lies over it
      await page.goto(`${stack().url}#board`);
      await at("done").waitFor();
      expect(await strip.textContent()).toContain("High water at the pier on Saturday is at 14:20.");
      await strip.getByRole("button", { name: "Close" }).click();
      expect(await strip.count()).toBe(0);
      expect(errors).toEqual([]);
      await page.context().close();
    }
  });
});
