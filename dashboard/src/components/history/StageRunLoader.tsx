import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Failed, Loading } from "@/components/ui/State";
import { fetchStageRun, type StageRunDetail } from "@/lib/api";
import { RenderBoundary } from "@/components/ui/RenderBoundary";
import { StageRunView } from "./StageRunView";

/** One Stage run's full log, fetched only once its step is opened: it can be megabytes of screen contents. */
export function StageRunLoader({ runId }: { runId: string }) {
  const [detail, setDetail] = useState<StageRunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    fetchStageRun(runId).then(setDetail).catch((e: unknown) => setError((e as Error).message)).finally(() => setLoading(false));
  }, [runId]);
  useEffect(load, [load]);

  return (
    <div className="mt-3 flex flex-col gap-2" data-testid="stage-run-loader">
      {loading && !detail && <Loading what="the Stage run" rows={2} />}
      {error && <Failed what="The Stage run" error={error} onRetry={load} />}
      {/* A run without its last line may still be going: reading it again shows what it has logged since. */}
      {!error && detail?.summary.status === "unfinished" && <Button className="self-start" busy={loading} onClick={load}>Read it again</Button>}
      {detail && <RenderBoundary what="This Stage run"><StageRunView detail={detail} /></RenderBoundary>}
    </div>
  );
}
