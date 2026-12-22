// What a page shows when it has nothing to show yet, nothing at all, or something went wrong. An outage never looks like "empty".
import type { CSSProperties, ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import type { PanelData } from "@/lib/panel";
import { Button, IconButton } from "./Button";

export function Loading({ what, rows = 3, height = "5rem" }: { what: string; rows?: number; height?: string }) {
  return (
    <div className="loading" role="status" aria-busy="true" style={{ "--h": height } as CSSProperties}>
      <span className="sr-only">Loading {what}</span>
      {Array.from({ length: rows }, (_, i) => <i key={i} />)}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="state" data-testid="empty"><h2>{title}</h2>{children}</div>;
}

export function Failed({ what, error, onRetry, stale = false }: { what: string; error: string; onRetry?: () => void; stale?: boolean }) {
  return (
    <div className="state" data-tone="bad" role="alert">
      <h2>{what} didn't {stale ? "update" : "load"}.</h2>
      <p>{plainError(error)}{stale && " What you see is from before."}</p>
      {onRetry && <Button onClick={onRetry}>Try again</Button>}
    </div>
  );
}

/** A page's data in whichever state it is: on its way, not reachable, or here. What was read before stays up when a refresh fails. */
export function Shown<T>({ panel, what, rows, height, children }: { panel: PanelData<T>; what: string; rows?: number; height?: string; children: (data: T) => ReactNode }) {
  return <>
    {panel.error && <Failed what={what} error={panel.error} stale={panel.data !== null} onRetry={() => void panel.reload()} />}
    {panel.data !== null ? children(panel.data) : !panel.error && <Loading what={what} rows={rows} height={height} />}
  </>;
}

export function Refresh({ panel, onRefresh }: { panel: Pick<PanelData<unknown>, "at" | "loading" | "reload">; onRefresh?: () => void }) {
  const at = panel.at?.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return <IconButton label={at ? `Refresh. Last read at ${at}` : "Refresh"} disabled={panel.loading} onClick={() => (onRefresh ? onRefresh() : void panel.reload())}><RefreshCw className={panel.loading ? "spin" : ""} aria-hidden /></IconButton>;
}

/** Browser and HTTP errors in words that say what to do. Anything the backend wrote itself is kept. */
export function plainError(error: string): string {
  if (/failed to fetch|dynamically imported module|importing a module|load failed|networkerror|network error/i.test(error)) return "Oni isn't answering. Once it is running on the Mac, this page fills in by itself.";
  if (/-> 5\d\d|\b503\b|backend is offline/i.test(error)) return "Oni answered with an error. If it lasts, restart it on the Mac.";
  if (/loopback-only/i.test(error)) return "This is only shown on the Mac itself, because it can contain private text.";
  return error;
}
