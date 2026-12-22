import { describe, expect, it } from "vitest";
import { about, ownerOf, question, say, taskTitle, untrusted, unwrap } from "./say";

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

describe("whose number it is", () => {
  const looked = JSON.stringify({ result: "Ines Duarte|mobile:+44 7700 900118;home:+44 7700 900119\nInes Moura|_$!<Mobile>!$_:+44 7700 900120\n" });
  it("reads what the Contacts tool really answers", () => {
    expect(ownerOf(looked, "+447700900119")).toBe("Ines Duarte");
    expect(ownerOf(looked, "+44 7700 900120")).toBe("Ines Moura");
  });
  it("names nobody when a digit differs, and both when two people share a number", () => {
    expect(ownerOf(looked, "+44 7700 900121")).toBeNull();
    expect(ownerOf(looked, "Ines")).toBeNull();
    expect(ownerOf("Ann|home:+44 7700 900118\nBen|home:+44 7700 900118", "+447700900118")).toBe("Ann or Ben");
  });
});

describe("what the real tools answer", () => {
  const said = (name: string, input: object, result: string, status: "ok" | "error" = "ok") => { const { text, gist } = say({ name: `mcp__oni__${name}`, input, status, preview: JSON.stringify({ result }) }); return [text, gist]; };
  it("counts the notes and not the line above them", () => {
    expect(said("search_vault", { query: "hinge" }, "Cite these paths when you use them.\n- A.md › Top: …x…\n- A.md › End (related passage): …y…\n- B.md: …z…")[1]).toBe("2 notes");
  });
  it("says where a fact really went", () => {
    expect(said("vault_writeback", { note: "Profile" }, "Recorded in 'Inbox.md' and logged ('Profile.md' is not Oni-authored).")).toEqual(["Recorded this in Inbox", null]);
    expect(said("vault_writeback", { note: "Tea" }, "Already recorded in 'Tea.md'; nothing written.")).toEqual(["Recorded this in Tea", "it was there already"]);
  });
  it("leaves no hole for an input that is missing, and no tags", () => {
    expect(say({ name: "mcp__oni__add_board_task", input: {}, status: "error", preview: "<tool_use_error>Error: No such tool</tool_use_error>" })).toEqual({ text: "Tried to add to your board", gist: "No such tool" });
  });
});
