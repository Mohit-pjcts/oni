// A negated LIST ("do NOT press Enter, Return, send or the microphone") must stay negated across its commas. Live: Stage read
// it as an order to send and pressed Send in a real WhatsApp chat on a task that said to leave the text unsent.
import { describe, expect, test } from "bun:test";
import { negatedAt, sendIntent } from "../src/compile.ts";

describe("negation across a list", () => {
  test.each([
    "Type this text into the message field: ok random thing about me. Do NOT press Enter, Return, send or the microphone.",
    "Draft a message to Sam but never send, post or submit it.",
    "Do not press Enter, Return, send, or post anything. Type hi in the box.",
    "Click the message box and type hello. Do not press Enter or the send button.",
    "Type hello in the message box. Do NOT press Enter, do NOT click send.",
  ])("is not an order to send: %s", (goal) => expect(sendIntent(goal)).toBe(false));

  test.each([
    "Send hi to Sam.",
    "Message Sam hi, then send it.",
    "Type hello. Do NOT send it, but then send a reply to Sam",
    "Don't wait, send hi to Sam.",
    "Do not press Enter and send hi to Sam.",
  ])("is still an order to send: %s", (goal) => expect(sendIntent(goal)).toBe(true));

  test("negatedAt only carries a negation across a comma or 'or', and only for short action items", () => {
    const g = "Do NOT press Enter, Return, send or the microphone";
    expect(negatedAt(g, g.indexOf("send"))).toBe(true);
    const h = "Do not wait, send hi";
    expect(negatedAt(h, h.indexOf("send"))).toBe(false);
  });
});
