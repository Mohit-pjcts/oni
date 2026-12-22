// Code that arrives when it is first wanted. React's own lazy() remembers a failed download for good, so a page first opened while
// Oni was restarting would stay broken. This one says so, keeps trying, and shows the page as soon as it is here.
import { useEffect, useState, type ComponentType } from "react";
import { Failed, Loading } from "@/components/ui/State";

const AGAIN_MS = 3000;

export interface Later<P> { (props: P): React.ReactNode; preload: () => Promise<void> }

/** `what` names it for the loading and failed states. Without one it is simply absent until it is here. */
export function later<P extends object>(load: () => Promise<{ default: ComponentType<P> }>, what?: string): Later<P> {
  let Ready: ComponentType<P> | null = null;
  const fetchIt = async () => { Ready ??= (await load()).default; };
  function Arriving(props: P) {
    const [here, setHere] = useState(Ready !== null), [error, setError] = useState<string | null>(null), [tries, setTries] = useState(0);
    useEffect(() => {
      if (here) return;
      let gone = false, timer: ReturnType<typeof setTimeout> | undefined;
      fetchIt().then(() => { if (!gone) setHere(true); }, (e: Error) => { if (!gone) { setError(e.message); timer = setTimeout(() => setTries((n) => n + 1), AGAIN_MS); } });
      return () => { gone = true; clearTimeout(timer); };
    }, [here, tries]);
    if (here && Ready) return <Ready {...props} />;
    if (!what) return null;
    return <div className="page-frame">{error ? <Failed what={what} error={error} onRetry={() => setTries((n) => n + 1)} /> : <Loading what={what} />}</div>;
  }
  return Object.assign(Arriving, { preload: () => fetchIt().catch(() => undefined) });
}
