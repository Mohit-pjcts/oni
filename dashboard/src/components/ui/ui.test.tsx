// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { later } from "@/lib/later";
import { Confirm, Dialog } from "./Dialog";
import { Menu } from "./Menu";
import { RenderBoundary } from "./RenderBoundary";

let host: HTMLDivElement, root: Root;
beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  // jsdom has <dialog> but not its modal behaviour; the browser tests cover that the focus stays inside.
  HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  HTMLDialogElement.prototype.close = function () { this.open = false; };
  host = document.body.appendChild(document.createElement("div")); root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); vi.unstubAllGlobals(); vi.useRealTimers(); });

const render = (ui: React.ReactNode) => act(async () => root.render(ui));
const press = (key: string) => act(async () => { document.activeElement!.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })); });
const here = () => document.activeElement?.textContent;

describe("Menu", () => {
  const pick = vi.fn();
  const menu = <Menu label="Options" trigger={(t) => <button {...t}>Open</button>} items={["Edit", "Move", "Delete"].map((label) => ({ key: label, label, disabled: label === "Move", onSelect: () => pick(label) }))} />;

  it("opens on the first item, skips what is disabled, wraps, and finds by letter", async () => {
    await render(menu);
    host.querySelector("button")!.focus();
    await press("ArrowDown");
    expect(here()).toBe("Edit");
    await press("ArrowDown"); expect(here()).toBe("Delete");
    await press("ArrowDown"); expect(here()).toBe("Edit");
    await press("d"); expect(here()).toBe("Delete");
    await press("Home"); expect(here()).toBe("Edit");
  });

  it("gives the focus back on Escape and after a choice", async () => {
    await render(menu);
    const button = host.querySelector("button")!;
    button.focus();
    await press("ArrowDown"); await press("Escape");
    expect(document.querySelector("[role=menu]")).toBeNull();
    expect(document.activeElement).toBe(button);
    await press("ArrowDown");
    await act(async () => (document.activeElement as HTMLElement).click());
    expect(pick).toHaveBeenCalledWith("Edit");
    expect(document.activeElement).toBe(button);
  });
});

describe("Dialog", () => {
  function Opener({ children }: { children: (close: () => void) => React.ReactNode }) {
    const [open, setOpen] = useState(false);
    return <><button onClick={() => setOpen(true)}>Open</button>{open && children(() => setOpen(false))}</>;
  }
  const open = async () => { const b = host.querySelector("button")!; b.focus(); await act(async () => b.click()); return b; };

  it("is named, starts on its first field and returns the focus when it closes", async () => {
    await render(<Opener>{(close) => <Dialog title="Edit task" onClose={close}><input aria-label="Title" /></Dialog>}</Opener>);
    const from = await open(), dialog = host.querySelector("dialog")!;
    expect(document.getElementById(dialog.getAttribute("aria-labelledby")!)?.textContent).toBe("Edit task");
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Title");
    await act(async () => { dialog.dispatchEvent(new Event("cancel", { cancelable: true })); });  // what Escape sends
    expect(host.querySelector("dialog")).toBeNull();
    expect(document.activeElement).toBe(from);
  });

  it("asks before deleting with the safe answer in hand, and stays open when it fails", async () => {
    const remove = vi.fn().mockRejectedValueOnce(new Error("no such task")).mockResolvedValueOnce(undefined);
    await render(<Opener>{(close) => <Confirm title="Delete?" yes="Delete task" onYes={remove} onClose={close}>It is gone for good.</Confirm>}</Opener>);
    await open();
    expect(here()).toBe("Keep it");
    const yes = [...host.querySelectorAll("button")].find((b) => b.textContent === "Delete task")!;
    await act(async () => yes.click());
    expect(host.querySelector("[role=alert]")?.textContent).toBe("no such task");
    await act(async () => yes.click());
    expect(host.querySelector("dialog")).toBeNull();
  });
});

describe("a page", () => {
  it("whose code could not be fetched says so, and comes as soon as it can", async () => {
    vi.useFakeTimers();
    const load = vi.fn().mockRejectedValueOnce(new Error("Failed to fetch dynamically imported module")).mockResolvedValueOnce({ default: () => <h1>Board</h1> });
    const Page = later(load, "The board");
    await render(<Page />);
    expect(host.querySelector("[role=alert]")?.textContent).toContain("Oni isn't answering");
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(host.querySelector("h1")?.textContent).toBe("Board");
  });

  it("with a record it cannot draw costs that page, not the window", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const Broken = () => { throw new Error("title is not a string"); };
    await render(<><p>still here</p><RenderBoundary what="Media"><Broken /></RenderBoundary></>);
    expect(host.textContent).toContain("still here");
    expect(host.querySelector("[role=alert]")?.textContent).toContain("Media can't be shown");
  });
});
