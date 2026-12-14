// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { StreamPanel } from "./StreamPanel";

it("renders the fetched transcript and scopes the composer when a recent Space is selected", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  const fetch = vi.fn(async (url: string) => {
    const path = new URL(url).pathname;
    if (path === "/stream/events") return new Response(new ReadableStream());
    if (path === "/spaces") return Response.json({ spaces: [{ id: "Math", status: "active", last_at: Date.now() / 1000, tainted: [] }], none: null });
    return Response.json({ messages: [{ id: 1, role: "user", space: "Math", content: "Example question", created_at: 100 }],
      running: {}, queued: {}, approvals: [] });
  });
  vi.stubGlobal("fetch", fetch);
  const host = document.createElement("div");
  const root = createRoot(host);
  const focus = vi.fn();
  try {
    await act(async () => root.render(<StreamPanel onFocus={focus} />));
    expect(host.querySelector('[data-testid="user-line"]')?.textContent).toContain("Example question");
    await act(async () => host.querySelector<HTMLButtonElement>('[data-testid="tab-Math"] button')!.click());
    expect(focus).toHaveBeenLastCalledWith("Math");
    expect(host.querySelector("textarea")?.placeholder).toBe("Message Oni in Math");
    expect(fetch.mock.calls.some(([url]) => url.includes("space=Math"))).toBe(true);
  } finally {
    await act(async () => root.unmount());
    vi.unstubAllGlobals();
  }
});
