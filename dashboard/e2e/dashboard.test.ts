import type { Browser, Page } from "playwright-core";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { openChrome, startStack, visit, type Stack } from "./stack";

let browser: Browser, stack: Stack;
beforeAll(async () => { [browser, stack] = await Promise.all([openChrome(), startStack()]); });
afterAll(async () => { await browser?.close(); await stack?.stop(); });

const box = (page: Page) => page.getByRole("textbox", { name: "Message Oni" });
const say = async (page: Page, text: string) => { await box(page).fill(text); await box(page).press("Enter"); };
const line = (page: Page, text: string) => page.getByTestId("user-line").filter({ hasText: text });
/** Everything Oni did for the last message: its steps, words and questions. */
const turn = (page: Page) => page.locator(".turn").last();
const settled = (page: Page) => page.getByTestId("reply").last();
const PLACES = ["calendar", "board", "journal", "background", "automations", "media", "cost"];

describe("the conversation", () => {
  it("shows a message at once, streams the answer word by word and then leaves one reply", async () => {
    const { page, errors } = await visit(browser, stack.url);
    await settled(page).waitFor();
    const before = await page.getByTestId("reply").count();
    // Hold the request back: the message must be on the page before Oni has answered it.
    let release = () => {};
    await page.route("**/stream", async (route) => { if (route.request().method() === "POST") await new Promise<void>((r) => { release = r; }); await route.continue(); });
    await say(page, "Where did I put the tide table?");
    await expect.poll(() => page.getByTestId("sending-line").textContent()).toContain("Where did I put the tide table?");
    release();
    const lengths: number[] = [];
    await page.locator(".prose.is-writing").first().waitFor();
    while (await page.locator(".prose.is-writing").count()) { lengths.push((await page.locator(".prose.is-writing").first().textContent().catch(() => ""))?.length ?? 0); await page.waitForTimeout(80); }
    expect(new Set(lengths).size).toBeGreaterThan(3);  // it grew, in several looks
    await expect.poll(() => page.getByTestId("reply").count()).toBe(before + 1);
    expect(await page.getByTestId("sending-line").count()).toBe(0);
    expect(await line(page, "Where did I put the tide table?").count()).toBe(1);
    expect(errors).toEqual([]);
    await page.context().close();
  });

  it("asks before it sends a message, and does what you answer", async () => {
    const { page } = await visit(browser, stack.url);
    for (const [button, outcome] of [["Don't send", /declined|didn't|not sent|won't|haven't/i], ["Send", /sent/i]] as const) {
      await say(page, "text the crew that I'm on my way");
      const gate = page.getByTestId("inline-approval").getByTestId("interrupt-gate");
      await gate.waitFor();
      await gate.getByRole("button", { name: new RegExp(`^${button}`) }).click();
      await gate.waitFor({ state: "detached" });
      await expect.poll(() => settled(page).textContent(), { timeout: 15_000 }).toMatch(outcome);
      await expect.poll(() => page.locator(".turn-status").count(), { timeout: 15_000 }).toBe(0);
    }
    await page.context().close();
  });

  it("keeps a question in reach on every other page", async () => {
    const { page } = await visit(browser, stack.url);
    await say(page, "text the crew that I'm late");
    await page.getByTestId("inline-approval").waitFor();
    await page.getByTestId("nav-rail-board").click();
    await page.getByTestId("foreign-approvals").getByRole("button", { name: "Look at it" }).click();
    const dialog = page.getByTestId("approvals");
    await dialog.getByRole("button", { name: /^Don't send/ }).click();
    await dialog.waitFor({ state: "detached" });
    await expect.poll(() => page.getByTestId("foreign-approvals").count()).toBe(0);
    await page.context().close();
  });

  it("switches Space without emptying the page, and remembers which one", async () => {
    const { page } = await visit(browser, stack.url);
    await settled(page).waitFor();
    await page.keyboard.press("Meta+k");
    await page.getByRole("combobox").fill("kelpie");
    await page.keyboard.press("Enter");
    await expect.poll(() => page.locator("[data-testid=tab-Kelpie] [aria-selected=true]").count()).toBe(1);
    await expect.poll(() => page.locator(".space-chip").allTextContents().then((all) => all.length > 0 && all.slice(0, -1).every((t) => t === "Kelpie"))).toBe(true);
    // Back to All: what was there is there again in the same frame, not after a request.
    await page.route("**/stream?*", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); });
    await page.locator("[data-testid=tab-all] button").click();
    expect(await page.getByTestId("user-line").count()).toBeGreaterThan(1);
    await page.locator("[data-testid=tab-Kelpie] button").click();
    await page.reload();
    await expect.poll(() => page.locator("[data-testid=tab-Kelpie] [aria-selected=true]").count()).toBe(1);
    await page.context().close();
  });

  it("carries on through a reload in the middle of an answer, once", async () => {
    const { page } = await visit(browser, stack.url);
    await say(page, "a long one about the harbour, reload test");
    await turn(page).getByTestId("tool-line").first().waitFor();
    await page.reload();
    const mine = line(page, "a long one about the harbour, reload test");
    await mine.waitFor();
    await turn(page).getByTestId("tool-line").first().waitFor();  // what it had already done is still there
    await page.getByRole("button", { name: "Stop", exact: true }).first().click();
    await turn(page).getByTestId("ended").waitFor();
    expect(await mine.count()).toBe(1);
    await page.reload();
    await mine.waitFor();
    await expect.poll(() => turn(page).getByTestId("ended").textContent()).toContain("You stopped this");
    await page.context().close();
  });

  it("still says after a reload that a message failed", async () => {
    const { page } = await visit(browser, stack.url);
    await say(page, "please fail this one");
    await turn(page).getByTestId("ended").waitFor();
    await page.reload();
    await line(page, "please fail this one").waitFor();
    await expect.poll(() => turn(page).getByTestId("ended").textContent()).toContain("This didn't finish");
    await page.context().close();
  });

  it("keeps a draft through other pages and a reload", async () => {
    const { page } = await visit(browser, stack.url);
    await box(page).fill("half a thought");
    await page.getByTestId("nav-rail-journal").click();
    await page.getByTestId("nav-rail-chat").click();
    expect(await box(page).inputValue()).toBe("half a thought");
    await page.reload();
    expect(await box(page).inputValue()).toBe("half a thought");
    await page.context().close();
  });
});

describe("getting around", () => {
  it("opens every page without a complaint in the console", async () => {
    const { page, errors } = await visit(browser, stack.url);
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
    const { page } = await visit(browser, stack.url);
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
    const { page } = await visit(browser, stack.url);
    await page.locator(".map-stage.is-ready").waitFor();
    await page.getByRole("button", { name: /^Reading mode/ }).click();
    expect(await page.locator(".map-stage").isVisible()).toBe(false);
    await page.reload();
    await settled(page).waitFor();
    expect(await page.locator("[data-view=read]").count()).toBe(1);
    await page.context().close();
  });

  it("adds, moves and deletes a task on the board", async () => {
    const { page } = await visit(browser, `${stack.url}#board`);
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

  for (const [width, height] of [[1440, 900], [1280, 800], [1024, 768], [390, 844]]) {
    it(`cuts nothing off at ${width} by ${height}, and everything pressable in the frame is large`, async () => {
      const { page } = await visit(browser, stack.url, { width, height });
      await settled(page).waitFor();
      const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>(".topbar button, .conversation-head button, .composer-row button, .map-tools button, .phonebar > button")]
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
});

describe("when something is wrong", () => {
  it("says calmly that Claude is signed out, and shows a page's own error as an error", async () => {
    const down = await startStack("error");
    try {
      const { page } = await visit(browser, down.url);
      await expect.poll(() => page.locator(".notices").textContent()).toContain("Claude's login has expired");
      await page.getByTestId("nav-rail-cost").click();
      await page.getByTestId("cost-panel").getByText("Can't be read right now.").first().waitFor();
      await page.context().close();
    } finally { await down.stop(); }
  });

  it("keeps an unsent message while Oni is gone, and recovers by itself", async () => {
    let own = await startStack();
    const { page } = await visit(browser, own.url);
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
