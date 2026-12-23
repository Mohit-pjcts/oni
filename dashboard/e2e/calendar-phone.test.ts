import { expect, it } from "vitest";
import { useStack, visit } from "./stack";

const { chrome, stack } = useStack();

it("keeps the chosen day in view and exposes all filters on a phone", async () => {
  const { page } = await visit(chrome(), stack().url, { width: 390, height: 844 });
  try {
    const bar = page.locator(".phonebar");
    await bar.getByRole("button", { name: "Calendar" }).click();
    const heading = page.getByTestId("agenda-heading");
    await heading.waitFor();
    await page.evaluate(async () => { await document.fonts.ready; });
    const first = await heading.innerText();
    const date = page.locator('.month-day:not([data-out])[aria-pressed=false]:has(.chip)').first();
    await date.click();
    expect(await heading.innerText()).not.toBe(first);
    const item = await page.getByTestId("agenda-item").first().boundingBox();
    expect(item!.y + 24).toBeLessThan((await bar.boundingBox())!.y);
    const toggle = page.getByRole("button", { name: /Filters/ });
    await toggle.click();
    const filters = page.locator("#calendar-filters");
    await filters.getByRole("button", { name: "Classes", exact: true }).click();
    await page.setViewportSize({ width: 320, height: 640 });
    expect(await filters.locator("button").evaluateAll((buttons) => buttons.every((b) => {
      const r = b.getBoundingClientRect();
      return r.left >= 0 && r.right <= innerWidth && r.height >= 44;
    }))).toBe(true);
    await toggle.click();
    expect(await filters.isVisible()).toBe(false);
    expect(await toggle.innerText()).toContain("1 off");
    await page.getByRole("button", { name: "Today", exact: true }).click();
    expect(await heading.innerText()).toBe(first);
    await date.click();
    const day = await heading.boundingBox();
    expect(day!.y + day!.height).toBeLessThan((await bar.boundingBox())!.y);
    await page.setViewportSize({ width: 1440, height: 900 });
    await filters.waitFor();
    expect(await toggle.isVisible()).toBe(false);
  } finally { await page.context().close(); }
});
