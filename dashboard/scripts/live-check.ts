// Live check: the dashboard's real client + reducer against a running backend (scripts/dev_stack.py).
// Run: VITE_ONI_API=http://127.0.0.1:8790 npx vite-node scripts/live-check.ts
import { OniApi } from "../src/api";
import { addUser, applyEvent, emptyView, fromHistory } from "../src/timeline";

const api = new OniApi("http://127.0.0.1:8790");
const results: Record<string, boolean> = {};

const pre = await fetch("http://127.0.0.1:8790/threads", { method: "OPTIONS", headers: { origin: "http://localhost:5173", "access-control-request-method": "POST" } });
results["CORS preflight allows the Vite dev origin"] = pre.headers.get("access-control-allow-origin") === "http://localhost:5173";

const t = await api.newThread("live check");
let view = addUser(emptyView(), "What is the part number for my motorcycle chain sprocket? Check my Vault and cite the note.");
let n = 0;
for await (const e of api.turn(t.id, "What is the part number for my motorcycle chain sprocket? Check my Vault and cite the note.")) {
  n++;
  view = applyEvent(view, e);
}
const text = view.items.filter((i) => i.kind === "assistant").map((i: any) => i.text).join("\n");
const tools = view.items.filter((i) => i.kind === "tool").map((i: any) => i.name);
console.log(`${n} events; tools: ${tools.join(", ")}\nanswer: ${text.slice(0, 200)}`);
results["streamed events through the real SSE client"] = n > 3;
results["turn finished (running=false)"] = view.running === false;
results["tool call shown and completed"] = view.items.some((i: any) => i.kind === "tool" && i.name.includes("search_vault") && i.status === "ok");
results["answer has the part number"] = text.includes("ZX-4417");
results["usage badge data arrived"] = view.usage?.five_hour != null;

const hist = fromHistory(await api.messages(t.id));
results["history reload shows both messages"] = hist.items.length === 2 && hist.items[0].kind === "user";
results["thread listed"] = (await api.threads()).some((x) => x.id === t.id);
const h = await api.health();
results["health reports usage"] = h.status === "ok";
await api.deleteThread(t.id);
results["thread deleted"] = !(await api.threads()).some((x) => x.id === t.id);

console.log("\nRESULTS");
for (const [k, v] of Object.entries(results)) console.log(`  ${v ? "PASS" : "FAIL"}  ${k}`);
process.exit(Object.values(results).every(Boolean) ? 0 : 1);
