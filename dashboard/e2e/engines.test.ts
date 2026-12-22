import { describe, expect, it } from "vitest";
import { say, settled, startStack, turn, useStack, visit } from "./stack";

const { chrome, stack } = useStack();

// A time that falls on another day is shown with its date, so late in the evening these say "23 Dec, 01:14".
describe("who answers", () => {
  it("shows Codex taking over half way, says why and until when, and Claude coming back", async () => {
    const { page, errors } = await visit(chrome(), stack().url);
    await settled(page).waitFor();
    const notice = page.getByTestId("engine-notice");
    expect(await notice.count()).toBe(0);

    await say(page, "Use up the limit");
    await turn(page).getByTestId("tool-line").first().waitFor();  // Claude had begun
    await turn(page).getByText("Codex took this over, because Claude's usage limit is reached for now.").waitFor();
    await expect.poll(() => settled(page).textContent(), { timeout: 15_000 }).toContain("Answered by Codex");
    await expect.poll(() => notice.textContent(), { timeout: 8000 }).toMatch(/^Codex is answering until (\d\d? \w{3}, )?\d\d:\d\d\. .*Only the memory pass and the Working Logs wait until then\./);
    await page.reload();
    await turn(page).getByText("Codex took this over").waitFor();
    await expect.poll(() => settled(page).textContent()).toContain("Answered by Codex");

    await say(page, "Bring Claude back");
    await notice.waitFor({ state: "detached", timeout: 15_000 });
    const answers = await page.getByTestId("reply").count();
    await say(page, "what do my notes say");
    await expect.poll(() => page.getByTestId("reply").count(), { timeout: 15_000 }).toBe(answers + 1);
    expect(await settled(page).textContent()).not.toContain("Answered by Codex");
    expect(errors).toEqual([]);
    await page.context().close();
  });

  it("says when neither can answer, what waits, and how to fix it", async () => {
    const down = await startStack("neither");
    try {
      const { page } = await visit(chrome(), down.url);
      const notice = page.getByTestId("engine-notice");
      await expect.poll(() => notice.textContent()).toMatch(/^Oni can't answer right now\. Claude's login has expired .*Codex can't step in before (\d\d? \w{3}, )?\d\d:\d\d\. All background jobs wait too\. To fix it, run claude auth login/);
      await say(page, "are you there");
      await turn(page).getByTestId("ended").getByText("Neither engine can answer right now").waitFor();
      await page.context().close();
    } finally { await down.stop(); }
  });
});
