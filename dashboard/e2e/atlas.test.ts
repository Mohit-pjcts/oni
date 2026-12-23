import { expect, it } from "vitest";
import { settled, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

it("opens tool details from the map without running a tool", async () => {
  const { page } = await visit(chrome(), stack().url);
  try {
    await settled(page).waitFor();
    const ports = page.locator(".map-port.is-on button");
    await ports.first().waitFor();
    expect(await ports.count()).toBeGreaterThan(8);
    // Every tool says what it is, in words, at a size that can be read and pressed.
    for (const { text, height, size } of await ports.evaluateAll((all) => all.map((el) => ({ text: el.textContent, height: Math.round(el.getBoundingClientRect().height), size: parseFloat(getComputedStyle(el).fontSize) })))) {
      expect(text).toBeTruthy();
      expect(height).toBeGreaterThanOrEqual(44);
      expect(size).toBeGreaterThanOrEqual(16);
    }
    const button = ports.first();
    const label = await button.textContent();
    await button.focus();
    await page.keyboard.press("Enter");
    const details = page.getByRole("dialog", { name: label! });
    await details.waitFor();
    expect(await details.getByRole("listitem").count()).toBeGreaterThan(0);
    await page.keyboard.press("Escape");
    await details.waitFor({ state: "hidden" });
    expect(await button.evaluate((el) => el === document.activeElement)).toBe(true);
  } finally { await page.context().close(); }
});

it("gives phone chat the full column and loads the map only on request", async () => {
  const page = await chrome().newPage({ viewport: { width: 390, height: 844 } });
  const graphs: string[] = [];
  page.on("request", (request) => { if (request.url().endsWith("/vault/graph")) graphs.push(request.url()); });
  try {
    await page.goto(stack().url);
    await settled(page).waitFor();
    await page.waitForTimeout(300); // Wait past the desktop map loading delay.
    const space = await page.evaluate(() => {
      const bar = document.querySelector(".topbar")!.getBoundingClientRect();
      const column = document.querySelector(".column")!.getBoundingClientRect();
      return { gap: column.top - bar.bottom, height: column.height };
    });
    expect(space.gap).toBe(0);
    expect(graphs).toHaveLength(0);
    const toggle = page.getByRole("button", { name: "Open or close the map" });
    await toggle.click();
    await page.locator(".map-stage.is-ready .map-port.is-on button").first().waitFor();
    expect(graphs.length).toBeGreaterThan(0);
    await toggle.click();
    await settled(page).waitFor();
    expect(await page.locator(".map-stage").count()).toBe(0);
  } finally { await page.context().close(); }
});
