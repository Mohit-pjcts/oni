import { describe, expect, it } from "vitest";
import { box, line, openSpace, say, settled, startStack, useStack, visit } from "./stack";

const { chrome, stack } = useStack();
const spaces = async (url: string) => (await (await fetch(`${url}spaces`)).json() as { spaces: { id: string; status: string }[] }).spaces;

describe("the message box", () => {
  it("takes a file that is dropped on it, and sends it along", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    const files = await page.evaluateHandle(() => { const d = new DataTransfer(); d.items.add(new File(["t,h\n0,1.2\n"], "tide-gauge.csv", { type: "text/csv" })); return d; });
    const zone = page.getByTestId("composer");
    await zone.dispatchEvent("dragover", { dataTransfer: files });
    await expect.poll(() => zone.getAttribute("data-over")).toBe("true");
    await zone.dispatchEvent("drop", { dataTransfer: files });
    await zone.getByText("tide-gauge.csv").waitFor();
    expect(await zone.getAttribute("data-over")).toBeNull();
    const sent = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/stream"));
    await say(page, "What does this file say about the depth?");
    expect((await sent).postDataJSON().attachments).toEqual([expect.stringContaining("tide-gauge.csv")]);
    await line(page, "What does this file say about the depth?").waitFor();
    expect(await zone.getByText("tide-gauge.csv").count()).toBe(0);
    expect(errors).toEqual([]);
    await page.context().close();
  });

  it("asks Oni to get ready when you go to write, once, in the Space you are in", async () => {
    const { page } = await visit(chrome(), stack().url);
    await openSpace(page, "Kelpie");
    const asked: string[] = [];
    page.on("request", (r) => { if (r.url().includes("/stream/warm")) asked.push(`${r.method()} ${new URL(r.url()).search}`); });
    await box(page).focus();
    await box(page).fill("where is");
    await box(page).blur();
    await box(page).focus();
    await expect.poll(() => asked).toEqual(["POST ?space=Kelpie"]);
    await page.context().close();
  });
});

describe("what Oni offers", () => {
  it("reopens an archived Space you name, and moves the message there", async () => {
    const { page } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    await say(page, "Where are my notes from Summer School");
    const offer = page.getByTestId("reopen-card");
    await offer.getByRole("button", { name: "Reopen it" }).click({ timeout: 15_000 });
    await offer.waitFor({ state: "detached" });
    await expect.poll(() => line(page, "Where are my notes from Summer School").locator(".space-chip").textContent(), { timeout: 15_000 }).toBe("Summer School");
    expect((await spaces(stack().url)).find((s) => s.id === "Summer School")?.status).toBe("active");
    await page.context().close();
  });

  it("makes a new Space for something new, and says so when that fails", async () => {
    const first = await startStack("empty");
    try {
      const { page } = await visit(chrome(), first.url);
      await say(page, "I joined the harbour choir and rehearsals start on Monday evening");
      const offer = page.getByTestId("suggest-card");
      await offer.waitFor({ timeout: 15_000 });
      await page.route("**/spaces", (r) => (r.request().method() === "POST" ? r.abort() : r.continue()));
      await offer.getByRole("button", { name: "Create it" }).click();
      await offer.getByRole("alert").waitFor();
      await page.unroute("**/spaces");
      await offer.getByRole("button", { name: "Create it" }).click();
      await offer.waitFor({ state: "detached" });
      await page.getByTestId("tab-Harbour Choir").getByRole("tab").waitFor();
      await expect.poll(() => line(page, "I joined the harbour choir").locator(".space-chip").textContent(), { timeout: 15_000 }).toBe("Harbour Choir");
      await page.context().close();
    } finally { await first.stop(); }
  });
});
