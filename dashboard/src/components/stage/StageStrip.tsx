// What Stage hears and does on the Mac's screen, while it happens: your words, the app, the latest step, Stop, then the result.
import { useEffect, useRef, useState } from "react";
import type { OniApi, StageGlance } from "@/api";
import type { LiveBus } from "@/live";
import { Button, IconButton } from "@/components/ui/Button";
import { X } from "lucide-react";

export const RESULT_STAYS_MS = 8000;
const LIVE = new Set<StageGlance["phase"]>(["listening", "acting"]);
const SAID: Partial<Record<StageGlance["phase"], string>> = { listening: "Listening", acting: "Working", done: "Done", failed: "Not finished", stopped: "Stopped" };

/** The newest glance worth showing. A result is shown only to someone who saw the work, and then goes away by itself. */
function useStageGlance(bus: LiveBus): [StageGlance | null, () => void] {
  const [shown, setShown] = useState<StageGlance | null>(null);
  const live = useRef(false);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const off = bus.subscribe((e) => {
      if (e.type !== "stage") return;
      const glance = e.data as StageGlance, was = live.current;
      live.current = LIVE.has(glance.phase);
      if (live.current) { clearTimeout(timer); setShown(glance); }
      else if (glance.phase === "off" || glance.phase === "idle") { if (was) { clearTimeout(timer); setShown(null); } }
      else if (was) { clearTimeout(timer); setShown(glance); timer = setTimeout(() => setShown(null), RESULT_STAYS_MS); }
    });
    return () => { off(); clearTimeout(timer); };
  }, [bus]);
  return [shown, () => setShown(null)];
}

export function StageStrip({ api, bus }: { api: OniApi; bus: LiveBus }) {
  const [glance, dismiss] = useStageGlance(bus);
  const [stopping, setStopping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const acting = glance?.phase === "acting", run = acting ? glance.run_id : null;
  useEffect(() => { setStopping(false); setError(null); }, [run]);  // a new run has a Stop of its own
  if (!glance) return null;

  const task = glance.tasks.find((t) => t.status === "running") ?? glance.tasks.at(-1);
  const line = LIVE.has(glance.phase) ? glance.words ?? task?.goal : task?.answer ?? task?.goal;
  const stop = () => {
    setStopping(true); setError(null);
    api.stopStage().catch(() => { setStopping(false); setError("Stage didn't answer, so it may still be working."); });
  };
  return (
    <section className="stage-strip" data-phase={glance.phase} data-testid="stage-strip" aria-label="On your screen">
      <p className="stage-strip-head">
        <span className="stage-strip-dot" aria-hidden />
        <strong role="status">{SAID[glance.phase]}{task?.app && glance.phase !== "listening" && ` in ${task.app}`}</strong>
      </p>
      {line && <p className="stage-strip-words">{line}</p>}
      {acting && glance.steps.length > 0 && <ol className="stage-strip-steps">{glance.steps.map((step, i) => <li key={`${i}-${step}`} aria-current={i === glance.steps.length - 1 ? "step" : undefined}>{step}</li>)}</ol>}
      {error && <p className="stage-strip-error" role="alert">{error}</p>}
      {acting && <Button className="stage-strip-stop" busy={stopping} onClick={stop}>Stop</Button>}
      {!LIVE.has(glance.phase) && <IconButton label="Close" className="stage-strip-close" onClick={dismiss}><X aria-hidden /></IconButton>}
    </section>
  );
}
