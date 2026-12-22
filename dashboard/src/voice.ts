/** Decides what the Voice tab does about a falling ElevenLabs balance during a call (pure, so it is unit-tested). */
export type CreditCheck = { credits_left: number; floor: number; low: boolean };

/** Warn once, when the balance first drops below the floor; never again for the same call. */
export const shouldWarn = (c: CreditCheck, alreadyWarned: boolean): boolean => c.low && !alreadyWarned;

/** What the agent is told to say. It is a system note, not Mohit's words, so the agent is told to stay brief. */
export const LOW_CREDITS_NOTE =
  "(System note, not from Mohit: their ElevenLabs voice credits are almost used up. Tell them so in one short sentence, say goodbye, and stop talking.)";

export const WARN_GRACE_MS = 12_000; // time for the agent to speak the notice before the call is ended
export const CHECK_EVERY_MS = 30_000;
