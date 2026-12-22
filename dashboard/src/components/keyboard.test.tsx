// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { A2UISurface } from "@/lib/api";
import { A2UIRenderer } from "./chat/A2UIRenderer";
import { InstrumentCard } from "./ui/instrument-card";

let host: HTMLElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});
const press = (el: EventTarget, key: string) => act(() => { el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })); });

it("a clickable card works from the keyboard, and leaves the keys of a button inside it alone", () => {
  const onClick = vi.fn();
  act(() => root.render(<InstrumentCard onClick={onClick} data-testid="card"><button>Delete</button></InstrumentCard>));
  const card = host.querySelector<HTMLElement>('[data-testid="card"]')!;
  expect(card.tabIndex).toBe(0);
  press(card, "Enter");
  press(card, " ");
  expect(onClick).toHaveBeenCalledTimes(2);
  press(card.querySelector("button")!, "Enter");
  expect(onClick).toHaveBeenCalledTimes(2);
});

it("a generated modal opens with Enter and closes with Escape", () => {
  const surface = { surfaceId: "s1", components: [
    { id: "root", component: "Modal", trigger: "t", content: "c" },
    { id: "t", component: "Text", text: "More" },
    { id: "c", component: "Text", text: "Details" },
  ] } as unknown as A2UISurface;
  act(() => root.render(<A2UIRenderer surface={surface} />));
  press(host.querySelector('[role="button"]')!, "Enter");
  expect(document.querySelector('[role="dialog"]')?.textContent).toBe("Details");
  press(window, "Escape");
  expect(document.querySelector('[role="dialog"]')).toBeNull();
});
