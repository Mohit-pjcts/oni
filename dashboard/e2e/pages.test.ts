import { describe, expect, it } from "vitest";
import { box, PLACES, settled, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

describe("getting around", () => {
  it("opens every page without a complaint in the console", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    for (const place of PLACES) {
      await page.getByTestId(`nav-rail-${place}`).click();
      const open = page.getByTestId(`page-${place}`);
      await open.locator("h1").waitFor();
      await expect.poll(() => open.locator(".loading").count()).toBe(0);
      expect(await open.getByRole("alert").count(), place).toBe(0);
    }
    await page.waitForTimeout(500);
    expect(errors).toEqual([]);
    await page.context().close();
  });

  it("is driven from the keyboard, and dialogs keep the focus", async () => {
    const { page } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    await page.keyboard.press("3");
    await page.getByTestId("page-board").locator("h1").waitFor();
    await page.keyboard.press("?");
    const keys = page.getByTestId("shortcuts");
    await keys.waitFor();
    for (let i = 0; i < 12; i++) { await page.keyboard.press("Tab"); expect(await page.evaluate(() => document.activeElement === document.body || !!document.activeElement?.closest("dialog"))).toBe(true); }
    await page.keyboard.press("Escape");
    await keys.waitFor({ state: "detached" });
    await page.keyboard.press("/");
    await expect.poll(() => box(page).evaluate((el) => el === document.activeElement)).toBe(true);
    await page.keyboard.type("3?");  // while writing, keys are letters
    expect(await box(page).inputValue()).toBe("3?");
    await page.context().close();
  });

  it("remembers reading mode, which hides the map", async () => {
    const { page } = await visit(chrome(), stack().url);
    await page.locator(".map-stage.is-ready").waitFor();
    await page.getByRole("button", { name: /^Reading mode/ }).click();
    expect(await page.locator(".map-stage").isVisible()).toBe(false);
    await page.reload();
    await settled(page).waitFor();
    expect(await page.locator("[data-view=read]").count()).toBe(1);
    await page.context().close();
  });

  it("adds, moves and deletes a task on the board", async () => {
    const { page } = await visit(chrome(), `${stack().url}#board`);
    await page.getByRole("button", { name: "Add task" }).click();
    await page.getByLabel("Title").fill("Grease the thruster");
    await page.getByTestId("task-form").getByRole("button", { name: "Add task" }).click();
    const card = page.getByRole("article", { name: "Grease the thruster" });
    await card.waitFor();
    await card.scrollIntoViewIfNeeded();
    const from = (await card.boundingBox())!, to = (await page.locator("[data-column=done]").boundingBox())!;
    await page.mouse.move(from.x + 40, from.y + from.height - 12); await page.mouse.down();
    await page.mouse.move(to.x + 60, to.y + 90, { steps: 8 }); await page.mouse.up();
    await expect.poll(() => page.locator("[data-column=done]").getByRole("article", { name: "Grease the thruster" }).count()).toBe(1);
    await page.reload();
    await page.locator("[data-column=done]").getByRole("button", { name: "Move, edit or delete Grease the thruster" }).click();
    await page.getByRole("menuitem", { name: "Delete" }).click();
    await page.getByRole("button", { name: "Delete task" }).click();
    await expect.poll(() => card.count()).toBe(0);
    await page.context().close();
  });
});
