import { describe, expect, it } from "vitest";
import type { VaultGraphData } from "../src/api";
import { useStack } from "./stack";
import type { SpaceInfo } from "../src/lib/stream";

for (const scenario of ["normal", "stage"]) describe(`Atlas overview with ${scenario} activity`, () => {
  const { chrome, stack } = useStack(scenario);
  it.each(["standard", "dense"])("shows all lands and keeps controls clear on the %s map", async (size) => {
    const page = await chrome().newPage({ viewport: { width: 1440, height: 900 } });
    try {
      if (size === "dense") await page.route("**/vault/graph", async (route) => {
        const response = await route.fetch();
        const graph: VaultGraphData = await response.json();
        graph.version += "-dense";
        for (const folder of ["Winter Workshops", "Community Garden", "Reading Group", "Travel Notebook", "Weekend Projects"]) {
          const hub = graph.nodes.length;
          for (let i = 0; i < 6; i++) {
            graph.nodes.push({ id: `${folder}/${i}.md`, title: String(i), folder, degree: i ? 1 : 5 });
            if (i) graph.links.push([hub, hub + i]);
          }
        }
        await route.fulfill({ response, json: graph });
      });
      await page.goto(stack().url);
      await page.locator(".map-stage.is-ready .map-territory.is-on").first().waitFor();
      await page.evaluate(async () => { await document.fonts.ready; });
      if (scenario === "stage") await page.locator('.stage-strip[data-phase="acting"]').waitFor();
      else expect(await page.getByTestId("stage-strip").count()).toBe(0);
      await page.waitForTimeout(750); // finish the camera movement caused by the strip
      const spaces: SpaceInfo[] = await page.evaluate(async () => (await (await fetch("/spaces")).json()).spaces);
      const homes = spaces.filter((s) => s.note).map((s) => s.id);
      expect(homes.length).toBeGreaterThan(0);
      const map = await page.locator(".map-names").evaluate((root) => {
        const names = Array.from(root.querySelectorAll(".map-territory"));
        const visible = names.filter((el) => {
          const rect = el.getBoundingClientRect();
          return el.classList.contains("is-on") && getComputedStyle(el).visibility === "visible" &&
            rect.width > 0 && rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight;
        });
        const tools = Array.from(root.querySelectorAll(".map-port.is-on button"));
        const boxes = [...visible, ...tools].map((el) => el.getBoundingClientRect());
        const overlap = boxes.some((a, i) => boxes.slice(i+1).some((b) =>
          a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top));
        return { hidden: names.length - visible.length, labels: visible.map((el) => el.textContent), overlap, tools: tools.length };
      });
      if (size === "dense") expect(map.labels.length + map.hidden).toBe(23);
      expect(map.labels).toEqual(expect.arrayContaining(homes));
      expect(map.hidden).toBe(0);
      expect(map.overlap).toBe(false);
      expect(map.tools).toBeGreaterThan(8);
    } finally { await page.context().close(); }
  });
});
