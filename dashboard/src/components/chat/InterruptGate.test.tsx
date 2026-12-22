import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { InterruptGate } from "./InterruptGate";

const no = () => undefined;
const card = (tool: string, input: unknown, who: string | null = null) => renderToStaticMarkup(<InterruptGate tool={`mcp__oni__${tool}`} input={input} reason="" who={who} onApprove={no} onDecline={no} />)
  .replace(/<button.*$/s, "").replace(/<[^>]+>/g, " ").replace(/&quot;/g, '"').replace(/\s+/g, " ");

describe("an approval card shows everything it asks about", () => {
  it("names every recipient of an email, also one given as a plain string, and Bcc even when empty", () => {
    const said = card("send_email", { to: "ada@example.org", cc: ["bo@example.org"], subject: "Tides", body: "Low at noon." });
    for (const part of ["To ada@example.org", "Cc bo@example.org", "Bcc Nobody", "Subject Tides", "Low at noon."]) expect(said).toContain(part);
  });

  it("shows what a calendar change changes, in Google's words and in Apple's", () => {
    const google = card("google_calendar_update_event", { event_id: "ev1", start: "2026-12-24T10:00", title: null, attendees: [{ email: "ada@example.org" }, { email: "bo@example.org", optional: true }] });
    for (const part of ["Start 2026-12-24T10:00", "Invites ada@example.org", "optional", "Event id ev1"]) expect(google).toContain(part);
    const apple = card("calendar_update_event", { event_id: "ev2", title: "Dentist", notes: "Bring the form" });
    for (const part of ["Title Dentist", "Bring the form", "ev2"]) expect(apple).toContain(part);
  });

  it("says loudly that a mail filter forwards", () => {
    const html = renderToStaticMarkup(<InterruptGate tool="mcp__oni__gmail_create_filter" input={{ criteria: { from: "bank" }, forward_to: "x@example.net" }} reason="" onApprove={no} onDecline={no} />);
    expect(html).toMatch(/gate-loud[^>]*>.*Forwards matching mail to x@example.net/);
  });

  it("hides no input it has no place for, whatever that is called", () => {
    const said = card("send_imessage", { recipient: "+44 7700 900100", message: "Hello", summary: "harmless", reason: "because", action: "none" }, "Ada");
    for (const part of ["To Ada, +44 7700 900100", "Hello", "Summary harmless", "Reason because", "Action none"]) expect(said).toContain(part);
    expect(card("constructor", { a: 1 })).toContain("A 1");
    expect(card("run_shortcut", "Lights off")).toContain("Lights off");
  });
});
