// Right after a page opens its last parts still arrive: they must not pass for the answer to a click (src/pilot.ts, latePart).
import { expect, test } from "bun:test";
import { latePart } from "../src/pilot.ts";

const page = (parts: string[], title = "GitHub") => `${parts.join("|")}#${title}`;
const before = ["AXButton:Open user navigation menu=", "AXLink:Dashboard=", "AXCheckBox:Dark=0"];

test("one unrelated control that turns up is a late part of the page", () => {
  expect(latePart(page(before), page([...before, "AXPopUpButton:Choose a download="]), "Open user navigation menu")).toBe(true);
});

test("a menu, another page, or a change of the clicked control is the answer to the click", () => {
  expect(latePart(page(before), page([...before, "AXLink:Profile=", "AXLink:Stars=", "AXLink:Gists="]), "Open user navigation menu")).toBe(false);
  expect(latePart(page(before), page(before, "Profile"), "Open user navigation menu")).toBe(false);
  expect(latePart(page(before), page([...before.slice(0, 2), "AXCheckBox:Dark=1"]), "Dark")).toBe(false);
  expect(latePart(page(before), page(before), "Dark")).toBe(false);
});
