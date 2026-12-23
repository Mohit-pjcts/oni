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

it("expands the phone preview into an interactive map and returns to chat", async () => {
  const { page } = await visit(chrome(), stack().url, { width: 390, height: 844 });
  try {
    await page.locator(".map-stage.is-ready").waitFor();
    const preview = page.getByRole("button", { name: "Open the map", exact: true });
    await preview.waitFor();
    expect(await page.locator(".map-names").isVisible()).toBe(false);
    await preview.click();
    const tool = page.locator(".map-port.is-on button").first();
    await tool.locator("svg.illustration").waitFor();
    await tool.click();
    await page.getByRole("dialog").waitFor();
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Back to chat", exact: true }).click();
    await preview.waitFor();
  } finally { await page.context().close(); }
});
