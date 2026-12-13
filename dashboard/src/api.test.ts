import { describe, expect, it } from "vitest";
import { SseParser } from "./api";

const block = (name: string, data: object) => `event: ${name}\r\ndata: ${JSON.stringify({ data, ts: 1 })}\r\n\r\n`;

describe("SseParser", () => {
  it("parses multiple events and skips comment pings", () => {
    const p = new SseParser();
    const out = p.push(`: ping\r\n\r\n${block("text", { text: "hi" })}${block("result", { is_error: false })}`);
    expect(out.map((e) => e.type)).toEqual(["text", "result"]);
    expect(out[0].data.text).toBe("hi");
  });
  it("reassembles an event split across chunks at any byte", () => {
    const whole = block("tool_use", { id: "t1", name: "Bash" });
    for (let cut = 1; cut < whole.length - 1; cut++) {
      const p = new SseParser();
      const got = [...p.push(whole.slice(0, cut)), ...p.push(whole.slice(cut))];
      expect(got).toHaveLength(1);
      expect(got[0].data.id).toBe("t1");
    }
  });
  it("drops a malformed block without losing later events", () => {
    const p = new SseParser();
    const out = p.push(`event: text\ndata: {not json\n\n${block("result", {})}`);
    expect(out.map((e) => e.type)).toEqual(["result"]);
  });
});
