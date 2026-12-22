import type { OnstageEntry } from "@/lib/api";
import { Disclosure } from "./Disclosure";
import { JsonBlock } from "./JsonBlock";
import { formatDuration, formatTimestamp, formatUsd } from "./format";

export function OnstageEntryCard({ entry }: { entry: OnstageEntry }) {
  const steps = entry.steps ?? [];
  const where = [entry.app, entry.window].filter(Boolean).join(", ");
  const cost = formatUsd(entry.usd);
  // The small facts about how it was answered, in the order they happened:
  // the screen capture, the model, the controls it saw, the answer's cost.
  const facts = [
    entry.model,
    typeof entry.controls === "number" ? `${entry.controls} controls seen` : null,
    typeof entry.captureMs === "number" ? `capture ${formatDuration(entry.captureMs)}` : null,
    typeof entry.ms === "number" ? `answer ${formatDuration(entry.ms)}` : null,
    cost,
  ].filter((fact): fact is string => Boolean(fact));

  return (
    <div className="run-task" data-testid="onstage-entry">
      <h4>{entry.question}</h4>
      <p className="text-ink-2"><time dateTime={entry.t}>{formatTimestamp(entry.t)}</time>{where && `, looking at ${where}`}</p>
      {steps.length > 0 && <ol>{steps.map((step, index) => <li key={index} data-testid="onstage-step">{step.say}</li>)}</ol>}
      <Disclosure label="Full log">
        <div className="flex flex-col gap-2 pt-2">
          {facts.length > 0 && <p className="text-ink-2">{facts.join(", ")}</p>}
          <JsonBlock value={entry} copyLabel="raw onstage entry" />
        </div>
      </Disclosure>
    </div>
  );
}
