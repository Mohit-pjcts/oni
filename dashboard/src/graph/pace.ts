const SLOW_MS = 45, ENOUGH = 4, REST_MS = 60_000;

/** Whether this computer can draw the camera's flights. Without graphics hardware every frame takes so long that the whole page
 *  waits for the map, so a flight that turns out slow ends at once, and for a minute the camera cuts instead of flying. */
export class Pace {
  private restUntil = -Infinity;

  /** After each frame of a flight, with the times between its frames so far: true when it should stop here. The middle one
   *  counts, so a single hiccup (a new map, a busy moment) stops nothing. */
  tooSlow(gaps: number[], now: number): boolean {
    if (gaps.length < ENOUGH) return false;
    const middle = [...gaps].sort((a, b) => a - b)[Math.floor(gaps.length / 2)];
    if (middle <= SLOW_MS) return false;
    this.restUntil = now + REST_MS;
    return true;
  }

  canFly(now: number): boolean { return now >= this.restUntil; }
}
