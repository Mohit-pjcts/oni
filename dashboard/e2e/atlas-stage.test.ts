import { expect, it } from "vitest";
import { useStack, visit } from "./stack";

const { chrome, stack } = useStack("stage");

it("keeps the conversation still as speech grows and respects reduced motion", async () => {
  await Promise.all([{ width: 1440, height: 900 }, { width: 390, height: 844 }].map(async (size) => {
    const { page } = await visit(chrome(), stack().url, size);
    try {
      await page.emulateMedia({ reducedMotion: "reduce" });
      const strip = page.getByTestId("stage-strip");
      await page.locator('.stage-strip[data-phase="listening"]').waitFor();
      const height = async () => (await strip.boundingBox())!.height;
      const initial = await height();
      expect(await strip.locator(".stage-strip-dot").evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
      await strip.getByRole("button", { name: "Stop" }).waitFor();
      expect(await height()).toBe(initial);
      await strip.locator("li:nth-child(3)").waitFor();
      expect(await height()).toBe(initial);
      expect(await strip.locator(".stage-strip-words").evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    } finally { await page.context().close(); }
  }));
});
