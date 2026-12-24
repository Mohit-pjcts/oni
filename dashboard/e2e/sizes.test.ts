import { expect, it } from "vitest";
import { PLACES, settled, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

for (const [width, height] of [[1440, 900], [1280, 800], [1024, 768], [390, 844]]) {
  it(`cuts nothing off at ${width} by ${height}, and everything pressable in the frame is large`, async () => {
    const { page } = await visit(chrome(), stack().url, { width, height });
    await settled(page).waitFor();
    const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".topbar button, .conversation-head button, .composer-row button, .city-tools button, .phonebar > button")]
      .filter((b) => b.offsetParent && b.offsetHeight < 47.5).map((b) => `${b.className} ${b.offsetHeight}`));
    expect(small).toEqual([]);
    for (const place of ["", ...PLACES]) {
      await page.evaluate((p) => { window.location.hash = p; }, place);
      await page.waitForTimeout(400);
      const over = await page.evaluate(() => {
        const bar = document.querySelector(".topbar")!, parts = [...bar.querySelectorAll<HTMLElement>("button, .wordmark")].filter((e) => e.offsetParent).map((e) => e.getBoundingClientRect()).sort((a, b) => a.left - b.left);
        return { page: document.documentElement.scrollWidth - innerWidth, bar: parts.some((r, i) => r.right > innerWidth || (i > 0 && r.left < parts[i - 1].right - 1)), body: [...document.querySelectorAll<HTMLElement>("main:not([hidden])")].some((m) => m.scrollWidth > m.clientWidth + 1) };
      });
      expect(over, place).toEqual({ page: 0, bar: false, body: false });
    }
    await page.context().close();
  });
}
