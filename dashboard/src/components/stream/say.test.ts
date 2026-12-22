import { describe, expect, it } from "vitest";
import { about, question, say, taskTitle, untrusted, unwrap } from "./say";

const line = (name: string, input: unknown, preview: string | null = null, status: "pending" | "ok" | "error" = "ok") => { const s = say({ name, input, preview, status }); return s.gist ? `${s.text}, ${s.gist}` : s.text; };

describe("say", () => {
  it("speaks plainly while running, when done and when it fails", () => {
    expect(line("mcp__oni__list_board_tasks", {}, null, "pending")).toBe("Checking your board");
    expect(line("mcp__oni__list_board_tasks", {}, '{"result": "ONI-1 a\\nONI-2 b"}')).toBe("Checked your board, 2 tasks");
    expect(line("mcp__oni__search_vault", { query: "hinge" }, '{"result": "- A.md: …x…"}')).toBe("Searched your notes for “hinge”, 1 note");
    expect(line("mcp__oni__codex_run", { task: "Plot it" }, '{"result": "Error: overloaded"}', "error")).toBe("Tried to hand a job to Codex: Plot it, overloaded");
    expect(line("mcp__oni__send_email", {}, "Mohit declined this action.", "error")).toBe("Didn't send an email, you said no");
  });
  it("names what has only just begun, before its input is known", () => {
    expect(about({ what: "tool", tool: "mcp__oni__search_vault" })).toBe("Searching your notes");
    expect(about({ what: "tool", tool: "mcp__oni__backstage" })).toBe("Working in the background");
    expect(about({ what: "thinking", tool: null })).toBe("Thinking");
  });
  it("gives no count when the result was cut", () => expect(line("mcp__oni__list_board_tasks", {}, '{"result": "ONI-1 a\\nONI-2 b…')).toBe("Checked your board"));
  it("copes with a missing input and an unknown tool", () => {
    expect(line("mcp__oni__search_vault", {})).toBe("Searched your notes");
    expect(line("mcp__oni__water_plants", { where: "x" })).toBe("Used water plants");
  });
});

it("unwraps results, whole or cut", () => {
  expect(unwrap('{"result": "a\\nb"}')).toBe("a\nb");
  expect(unwrap('{"result": "a\\nb…')).toBe("a\nb…");
  expect(unwrap("[{'type': 'text', 'text': 'Two fit.'}]")).toBe("Two fit.");
});

it("titles a scheduled task without its instructions", () => {
  expect(taskTitle("⏰ Tell me to feed the starter")).toBe("Tell me to feed the starter");
  expect(taskTitle("⏰ Check tomorrow's rain and tell me whether to move the long run")).toBe("Check tomorrow's rain");
  expect(taskTitle(`⏰ Weekly review. ${"Read every note. ".repeat(40)}`)).toBe("Weekly review");
});

it("asks with the action on the button and names the source in words", () => {
  expect(question("mcp__oni__send_imessage", {})).toEqual({ title: "Send this message?", yes: "Send message", no: "Don't send" });
  expect(question("mcp__oni__schedule_delete", {}).title).toBe("Remove an event from your calendar?");
  expect(question("Trusted Sources", { new_lines: "site: example.net" })).toEqual({ title: "Did you add this to Trusted Sources?", yes: "Yes, I added it", no: "No, don't trust it" });
  expect(untrusted("form_open read https://bookings.example.net/mirante, which is not a trusted site")).toBe("a page on bookings.example.net");
});
