// bun run src/cli.ts "compute 128 x 37 in Calculator"
import type { Task } from "./contracts.ts";
import { OniBrain } from "./decide.ts";
import { CodeFirstHelper } from "./helper.ts";
import { CliDriver } from "./driver.ts";
import { RunLogger } from "./logger.ts";
import { runCommand } from "./manager.ts";

const args = process.argv.slice(2);
const command = args.filter((a) => !a.startsWith("--")).join(" ");
if (!command) {
  console.log('usage: bun run src/cli.ts "<what the agents should do>"');
  process.exit(1);
}

const runId = `cli-${new Date().toISOString().replace(/[:.]/g, "-")}`;
const log = new RunLogger(runId);
log.subscribe((l) => {
  if (l.type === "run_start") console.log(`plan: ${l.tasks.map((t) => `${t.agent} → ${t.app}: ${t.goal}`).join("  |  ")}`);
  if (l.type === "step") {
    const d = l.decision;
    console.log(`  ${l.agent} s${l.step} ${d.backend}:${d.kind}${d.item !== undefined ? `#${d.item}` : ""} conf ${d.gate.toFixed(2)} · ${l.acted} · obs ${l.ms.observe} / decide ${l.ms.decide} / act ${l.ms.act} ms`);
  }
  if (l.type === "helper") console.log(`  ${l.agent} ${l.what}: ${l.detail} · ${l.ms} ms`);
  if (l.type === "task_end") {
    const t: Task = l.task;
    console.log(`${t.status === "done" ? "DONE  " : "FAILED"} ${t.agent} ${t.app}: ${t.answer ?? t.exception?.reason ?? ""} (${t.seconds.toFixed(1)} s, ${t.steps} steps, ${t.llmCalls.length ? "asked Oni ×" + t.llmCalls.length + ": " + t.llmCalls.join("; ") : "by code alone"})`);
  }
});
const driver = new CliDriver();
const res = await runCommand({
  runId, command,
  makeBrain: () => new OniBrain(),
  helper: new CodeFirstHelper(), driver, log, signal: new AbortController().signal,
});
const t = res.totals;
console.log(`\n${t.done}/${t.tasks} done in ${t.seconds.toFixed(1)} s · ${t.decisions} decisions (median ${t.medianDecideMs} ms)`);
console.log(`log: ${log.file}`);
process.exit(0);
