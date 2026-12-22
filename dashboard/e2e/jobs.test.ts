import type { Page } from "playwright-core";
import { describe, expect, it } from "vitest";
import { useStack, visit } from "./stack";

const { chrome, stack } = useStack();
const task = (page: Page, text: string) => page.getByTestId("scheduled-task").filter({ hasText: text });

describe("scheduled tasks", () => {
  it("are listed soonest first, and cancelled only after you say so", async () => {
    const { page, errors } = await visit(chrome(), `${stack().url}#automations`);
    const water = task(page, "Text me the slack water times");
    await water.waitFor();
    expect(await page.getByTestId("scheduled-task").first().textContent()).toContain("Every day, in Kelpie");
    await water.getByRole("button", { name: /^Cancel/ }).click();
    const ask = page.getByRole("dialog", { name: "Cancel this task?" });
    await expect.poll(() => ask.textContent()).toContain("won't run again");
    await ask.getByRole("button", { name: "Keep it" }).click();
    expect(await water.count()).toBe(1);

    await water.getByRole("button", { name: /^Cancel/ }).click();
    await ask.getByRole("button", { name: "Cancel task" }).click();
    await ask.waitFor({ state: "detached" });
    await page.getByText("Past tasks (4)").click();
    await expect.poll(() => water.textContent()).toMatch(/Cancelled/);
    await expect.poll(() => task(page, "Send me the packing list").textContent()).toContain("Oni was not running");
    await page.reload();
    await task(page, "Check for new replies").waitFor();
    expect(await water.isVisible()).toBe(false);
    expect(errors).toEqual([]);
    await page.context().close();
  });
});

describe("automations", () => {
  it("remembers the Instagram switch across a reload", async () => {
    const { page } = await visit(chrome(), stack().url + "#automations");
    const toggle = page.getByRole("switch", { name: "Reply to Instagram mentions" });
    await toggle.click();
    await expect.poll(() => toggle.isChecked()).toBe(false);
    await page.reload();
    await toggle.waitFor();
    expect(await toggle.isChecked()).toBe(false);
    await page.context().close();
  });
  it("run when asked, and ask first if they send something", async () => {
    const { page, errors } = await visit(chrome(), `${stack().url}#automations`);
    const row = (name: string) => page.getByTestId("automation-row").filter({ hasText: name });
    await row("Tide check").getByRole("button", { name: "Run now" }).click();
    await page.getByRole("status").getByText("Tide check is done.").waitFor({ timeout: 15_000 });
    await expect.poll(() => row("Tide check").locator(".runs tr").first().textContent()).toContain("Today");

    await row("Sunday training summary").getByRole("button", { name: "Run now" }).click();
    const ask = page.getByRole("dialog", { name: /^Run Sunday training summary now/ });
    expect(await ask.textContent()).toContain("without asking");
    await ask.getByRole("button", { name: "Keep it" }).click();
    expect(await row("Sunday training summary").getByRole("button", { name: "Run now" }).count()).toBe(1);

    const on = row("Tide check").getByRole("switch");
    await on.click();
    await expect.poll(async () => (await (await fetch(`${stack().url}automations`)).json() as { name: string; enabled: boolean }[]).find((a) => a.name === "Tide check")?.enabled).toBe(false);
    expect(errors).toEqual([]);
    await page.context().close();
  });
});

describe("the brief and the alerts", () => {
  it("do what their buttons say", async () => {
    const { page, errors } = await visit(chrome(), `${stack().url}#background`);
    const open = page.getByTestId("page-background");
    await open.getByRole("button", { name: "Write one now" }).click();
    await open.getByText("The brief is ready. It is the first one below.").waitFor({ timeout: 15_000 });
    expect(await open.locator(".entries").first().locator("li").first().textContent()).toContain("Studio crit at 10:00");

    await open.getByRole("button", { name: "Check now" }).click();
    await open.getByText(/^Checked\./).waitFor({ timeout: 15_000 });

    await open.getByRole("button", { name: "Clear", exact: true }).click();
    const ask = page.getByRole("dialog", { name: "Clear the earlier alerts?" });
    await ask.getByRole("button", { name: "Clear alerts" }).click();
    await ask.waitFor({ state: "detached" });
    await open.getByText("None yet.").waitFor();
    expect(errors).toEqual([]);
    await page.context().close();
  });
});
