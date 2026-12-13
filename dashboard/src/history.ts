/** Pure helpers for the History tab (kept out of the component so they are unit-tested). */

export const fmtDuration = (s: number): string => (s < 1 ? `${Math.round(s * 1000)} ms` : s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`);

/** One line describing a tool input, without dumping a big payload into the list. */
export function inputOneLiner(input: unknown, max = 110): string {
  if (input == null) return "";
  const text = typeof input === "string" ? input : Object.entries(input as Record<string, unknown>).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ");
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/** "oni__search_vault" / "mcp__oni__search_vault" -> "search_vault". */
export const toolLabel = (name: string): string => name.replace(/^mcp__/, "").replace(/^oni__/, "");

export type Flag = { text: string; tone: "ok" | "warn" | "bad" };
export function turnFlags(t: { status: string; tainted: boolean; tool_errors: number; approvals: number }): Flag[] {
  const flags: Flag[] = [];
  if (t.status === "error") flags.push({ text: "error", tone: "bad" });
  if (t.status === "running") flags.push({ text: "running", tone: "warn" });
  if (t.tainted) flags.push({ text: "tainted", tone: "warn" });
  if (t.tool_errors) flags.push({ text: `${t.tool_errors} failed`, tone: "bad" });
  if (t.approvals) flags.push({ text: `${t.approvals} approval${t.approvals > 1 ? "s" : ""}`, tone: "warn" });
  return flags;
}
