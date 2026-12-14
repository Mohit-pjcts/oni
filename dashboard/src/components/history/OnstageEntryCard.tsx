import { Chip } from "@/components/ui/chip";
import { InstrumentCard } from "@/components/ui/instrument-card";
import type { OnstageEntry } from "@/lib/api";
import { Disclosure } from "./Disclosure";
import { JsonBlock } from "./JsonBlock";
import { formatDuration, formatTimestamp, formatUsd } from "./format";

export function OnstageEntryCard({ entry }: { entry: OnstageEntry }) {
  const steps = entry.steps ?? [];
  const where = [entry.app, entry.window].filter(Boolean).join(" · ");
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
    <InstrumentCard
      className="p-3"
      eyebrow={<span title={entry.t}>{formatTimestamp(entry.t)}</span>}
      data-testid="onstage-entry"
    >
      <div className="flex flex-col gap-2">
        <p className="whitespace-pre-wrap break-words text-sm font-medium">{entry.question}</p>
        {where && <p className="break-words font-mono text-xs text-muted-foreground">{where}</p>}
        {steps.length > 0 && (
          <ol className="flex flex-col gap-1.5">
            {steps.map((step, index) => (
              <li key={index} className="flex gap-2 text-sm" data-testid="onstage-step">
                <span className="shrink-0 font-mono text-xs text-muted-foreground">
                  {`${index + 1}.`}
                </span>
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{step.say}</span>
                {typeof step.shapes === "number" && step.shapes > 0 && (
                  <Chip className="shrink-0 self-start">{`${step.shapes} drawn`}</Chip>
                )}
              </li>
            ))}
          </ol>
        )}
        {facts.length > 0 && (
          <p className="font-mono text-[0.7rem] text-muted-foreground">{facts.join(" · ")}</p>
        )}
        <Disclosure label="raw">
          <JsonBlock value={entry} copyLabel="raw onstage entry" />
        </Disclosure>
      </div>
    </InstrumentCard>
  );
}
