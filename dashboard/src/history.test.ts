import { describe, expect, it } from "vitest";
import { fmtDuration, inputOneLiner, toolLabel, turnFlags } from "./history";

describe("history helpers", () => {
  it("formats durations at three scales", () => {
    expect(fmtDuration(0.25)).toBe("250 ms");
    expect(fmtDuration(7.04)).toBe("7.0 s");
    expect(fmtDuration(125)).toBe("2 min 5 s");
  });
  it("summarises an input on one clipped line", () => {
    expect(inputOneLiner({ query: "COMP2119 late\npolicy", n: 3 })).toBe("query: COMP2119 late policy, n: 3");
    expect(inputOneLiner("x".repeat(300)).length).toBe(111);
    expect(inputOneLiner(null)).toBe("");
  });
  it("strips the MCP prefixes from tool names", () => {
    expect(toolLabel("mcp__oni__search_vault")).toBe("search_vault");
    expect(toolLabel("Bash")).toBe("Bash");
  });
  it("flags tainted, failed and errored turns", () => {
    expect(turnFlags({ status: "ok", tainted: false, tool_errors: 0, approvals: 0 })).toEqual([]);
    expect(turnFlags({ status: "error", tainted: true, tool_errors: 2, approvals: 1 }).map((f) => f.text)).toEqual(["error", "tainted", "2 failed", "1 approval"]);
  });
});
