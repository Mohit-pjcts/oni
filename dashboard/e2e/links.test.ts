import { describe, expect, it } from "vitest";
import { say, settled, turn, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

describe("what a step opens", () => {
  it("a note in the City opens in Obsidian", async () => {
    const { page } = await visit(chrome(), stack().url);
    await page.locator(".city.is-ready").waitFor();
    // Note where the page wants to go, and stay: the app itself must not open.
    await page.evaluate(() => {
      const w = window as unknown as { went: string[]; navigation: EventTarget };
      w.went = [];
      w.navigation.addEventListener("navigate", (e) => { const to = (e as unknown as { destination: { url: string } }).destination.url; if (!to.startsWith("http")) { w.went.push(to); e.preventDefault(); } });
    });
    await say(page, "what do my notes say");
    await turn(page).getByText("Read Depth Controller").waitFor({ timeout: 15_000 });
    await expect.poll(() => page.locator(".turn-status").count(), { timeout: 15_000 }).toBe(0);
    let last = "";
    const pin = page.locator(".city-mark").last();
    await expect.poll(async () => { const now = JSON.stringify(await pin.boundingBox()), still = now === last; last = now; return still; }, { interval: 300 }).toBe(true);  // the camera has come to rest
    const at = (await pin.boundingBox())!;
    await page.mouse.click(at.x + at.width / 2, at.y + at.height / 2);
    const went = await page.evaluate(() => (window as unknown as { went: string[] }).went);
    expect(went).toHaveLength(1);
    expect(decodeURIComponent(went[0])).toMatch(/^obsidian:\/\/open\?path=\/.*\/OniVault\/Projects\/Kelpie\/Depth Controller\.md$/);
    await page.context().close();
  });

  it("work on a screen shows what was done there, and an answer on the screen what was said", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    const stage = page.getByTestId("tool-line").filter({ hasText: "Worked in Numbers in the background" });
    await stage.getByRole("button").first().click();
    await stage.getByText("Export the Kelpie bill of materials as PDF").first().waitFor();
    await expect.poll(() => stage.getByRole("alert").count()).toBe(0);
    const onstage = page.getByTestId("tool-line").filter({ hasText: "Looked at your screen" });
    await onstage.getByRole("button").first().click();
    await expect.poll(() => onstage.locator(".step-detail").textContent()).toContain("serial port");
    expect(errors).toEqual([]);
    await page.context().close();
  });
});

describe("Talk", () => {
  it("fetches its library only when pressed, and starts on a screen that says it is connecting", async () => {
    const { page } = await visit(chrome(), stack().url);
    const library: string[] = [];
    page.on("request", (r) => { if (/\/assets\/web-/.test(r.url())) library.push(r.url()); });
    await settled(page).waitFor();
    await page.getByTestId("nav-rail-cost").click();
    await page.waitForTimeout(3500);  // by now every page is fetched ahead
    await page.getByTestId("nav-rail-chat").click();
    expect(library).toEqual([]);

    let refuse = () => {};
    await page.route("**/voice/session", async (r) => { await new Promise<void>((go) => { refuse = go; }); await r.fulfill({ status: 409, json: { detail: "Not enough credits for a voice session." } }); });
    const talk = page.getByRole("button", { name: /Talk/ });
    await talk.click();
    await expect.poll(() => page.locator(".composer .spin").count()).toBe(1);
    await expect.poll(() => library.length).toBe(1);
    refuse();
    await page.getByRole("alert").getByText("Not enough credits for a voice session.").waitFor();
    await expect.poll(() => talk.isEnabled()).toBe(true);
    await page.context().close();
  });
});
