// The approval card: a question, exactly what will happen, and two buttons that say what they do. What it shows is always the
// tool's real input, all of it: a summary, or a field quietly left out, is the one thing this card exists to prevent.
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { question, whyAsked } from "@/components/stream/say";
import { shortTool } from "@/lib/stream";
import { BODIES } from "./gate/bodies";
import { Others, type Input } from "./gate/parts";

export function InterruptGate({ tool, input, reason, onApprove, onDecline, taintOnly = false, who = null }: {
  tool: string; input: unknown; reason: string; onApprove: () => void; onDecline: () => void;
  /** It asks only because the Space read something untrusted: the action itself would not normally ask. */
  taintOnly?: boolean;
  /** Who a phone number belongs to, when this turn looked it up in Contacts. */
  who?: string | null;
}) {
  const given: Input = input && typeof input === "object" && !Array.isArray(input) ? (input as Input) : input === null || input === undefined ? {} : { input };
  const body = Object.hasOwn(BODIES, shortTool(tool)) ? BODIES[shortTool(tool)] : undefined, others = Object.fromEntries(Object.entries(given).filter(([k]) => !body?.shows.includes(k)));
  const ask = question(tool, given), why = reason || taintOnly ? whyAsked(reason, taintOnly) : null;
  // One press, one answer: the buttons rest until the question goes away, and come back if the answer never arrived.
  const [answered, setAnswered] = useState<"yes" | "no" | null>(null);
  useEffect(() => { if (!answered) return; const id = setTimeout(() => setAnswered(null), 8000); return () => clearTimeout(id); }, [answered]);
  const answer = (which: "yes" | "no") => { if (answered) return; setAnswered(which); (which === "yes" ? onApprove : onDecline)(); };
  return (
    <section className="gate" data-testid="interrupt-gate" aria-label={ask.title}>
      <h4>{ask.title}</h4>
      <div className="gate-body gate-fields">{body?.draw(given, who)}<Others input={others} /></div>
      {why && <p className="gate-why">{why}</p>}
      <div className="actions">
        <Button kind="primary" onClick={() => answer("yes")} busy={answered === "yes"} disabled={!!answered}>{ask.yes}</Button>
        <Button onClick={() => answer("no")} busy={answered === "no"} disabled={!!answered}>{ask.no}</Button>
      </div>
    </section>
  );
}
