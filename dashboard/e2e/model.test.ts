import { describe, expect, it } from "vitest";
import { settled, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

describe("the model picker", () => {
  it("changes the model and the effort, for this window and the next", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    const chip = page.getByTestId("model-chip");
    await expect.poll(() => chip.textContent()).toBe("Sonnet 5.6 · Medium");
    await chip.click();
    await page.getByRole("menuitemradio", { name: "Opus 5.6" }).click();
    await expect.poll(() => chip.textContent()).toBe("Opus 5.6 · Medium");
    await chip.click();
    expect(await page.getByRole("menuitemradio", { checked: true }).allTextContents()).toEqual(["Opus 5.6", "Medium effort"]);
    await page.getByRole("menuitemradio", { name: "Low effort" }).click();
    await expect.poll(() => chip.textContent()).toBe("Opus 5.6 · Low");
    const other = await visit(chrome(), stack().url);
    await expect.poll(() => other.page.getByTestId("model-chip").textContent()).toBe("Opus 5.6 · Low");
    expect([...errors, ...other.errors]).toEqual([]);
    await page.context().close(); await other.page.context().close();
  });

  it("fits next to the Space and the buttons on a phone", async () => {
    const { page } = await visit(chrome(), stack().url, { width: 390, height: 844 });
    await page.getByTestId("model-chip").waitFor();
    const [chip, box, send] = await Promise.all([page.getByTestId("model-chip"), page.getByTestId("composer"), page.getByRole("button", { name: "Send", exact: true })].map((l) => l.boundingBox()));
    expect(chip!.height).toBeGreaterThanOrEqual(44);
    expect(send!.x + send!.width).toBeLessThanOrEqual(box!.x + box!.width);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.context().close();
  });
});
