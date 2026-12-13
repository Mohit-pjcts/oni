// One shared connection to the backend's /live feed, fanned out to whoever is listening (the Vault and agent panes).
import type { OniApi, OniEvent } from "./api";

export type LiveListener = (e: OniEvent) => void;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export class LiveBus {
  private listeners = new Set<LiveListener>();
  private ctl: AbortController | null = null;
  private running = false;
  connected = false;

  constructor(private api: OniApi) {}

  subscribe(fn: LiveListener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    void this.loop();
  }

  stop(): void {
    this.running = false;
    this.ctl?.abort();
  }

  private async loop(): Promise<void> {
    let backoff = 500;
    while (this.running) {
      this.ctl = new AbortController();
      try {
        for await (const e of this.api.live(this.ctl.signal)) {
          this.connected = true; backoff = 500;
          for (const fn of this.listeners) fn(e);
        }
      } catch { /* dropped or aborted: reconnect below unless stopped */ }
      this.connected = false;
      if (this.running) { await sleep(backoff); backoff = Math.min(backoff * 2, 8000); }
    }
  }
}
