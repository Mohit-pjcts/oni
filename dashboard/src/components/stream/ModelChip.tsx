// Which model answers, and with how much effort: one choice for every Space, kept by the backend (src/oni/choice.py).
import { useEffect, useState } from "react";
import { ChevronDown } from "lucide-react";
import { Menu } from "@/components/ui/Menu";
import { streamApi, type Effort, type ModelChoice } from "@/lib/stream";

const EFFORTS: Record<Effort, { short: string; name: string }> = {
  low: { short: "Low", name: "Low effort (fastest)" }, medium: { short: "Medium", name: "Medium effort" }, high: { short: "High", name: "High effort" },
  xhigh: { short: "Extra high", name: "Extra high effort" }, max: { short: "Max", name: "Max effort (slowest)" },
};

export function ModelChip({ onError }: { onError: (text: string) => void }) {
  const [now, setNow] = useState<ModelChoice | null>(null);
  useEffect(() => {
    // Another window may have changed it, so it is read again whenever this one comes back.
    const read = () => void streamApi.model().then(setNow, () => undefined);
    read();
    window.addEventListener("focus", read);
    return () => window.removeEventListener("focus", read);
  }, []);
  if (!now) return null;

  const change = (to: { model?: string; effort?: Effort }) => void streamApi.setModel(to).then(setNow, (e) => onError(`The model wasn't changed. ${(e as Error).message}`));
  const model = now.models.find((m) => m.id === now.model)?.name ?? now.model, effort = EFFORTS[now.effort].short;
  const items = [
    ...now.models.map((m) => ({ key: m.id, label: m.name, selected: m.id === now.model, onSelect: () => change({ model: m.id }) })),
    ...now.efforts.map((e, i) => ({ key: e, label: EFFORTS[e].name, selected: e === now.effort, ruleAbove: i === 0, onSelect: () => change({ effort: e }) })),
  ];
  return (
    <Menu label="Model and effort" items={items} trigger={(t) => (
      <button type="button" className="space-chip model-chip" data-testid="model-chip" {...t} aria-label={`Model: ${model}, ${effort.toLowerCase()} effort. Change it`} title="Which model answers, and with how much effort">
        <span>{model}<span className="wide-only"> · {effort}</span></span><ChevronDown aria-hidden />
      </button>
    )} />
  );
}
