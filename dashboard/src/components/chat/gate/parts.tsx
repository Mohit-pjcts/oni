// What every approval card is built from. Nothing here may paraphrase, shorten or leave out what the action was given.
import type { ReactNode } from "react";

export type Input = Record<string, unknown>;

/** Any value as text, in full. A value of the wrong kind is shown as it came, never as if it were missing. */
export const text = (v: unknown): string => (v === null || v === undefined ? "" : typeof v === "string" ? v : JSON.stringify(v, null, 2));

/** Recipients, labels, guests: one string or a list, of words or of records with an email. */
const names = (v: unknown): string[] => (v === null || v === undefined || v === "" ? [] : Array.isArray(v) ? v : [v]).map((x: unknown) => {
  const r = x && typeof x === "object" ? (x as Input) : null;
  return r && Object.keys(r).length === 1 && typeof r.email === "string" ? r.email : text(x);
});

export const Verbatim = ({ label, children, testId }: { label?: string; children: string; testId?: string }) => <div>{label && <span className="gate-label">{label}</span>}<pre className="gate-verbatim" data-testid={testId}>{children}</pre></div>;
export const Field = ({ label, children }: { label: string; children: ReactNode }) => <div className="gate-field"><span>{label}</span> <span>{children}</span></div>;
export const Names = ({ label, of }: { label: string; of: unknown }) => <Field label={label}>{names(of).join(", ") || "Nobody"}</Field>;
/** The same, for what need not be there. */
export const SomeNames = ({ label, of }: { label: string; of: unknown }) => (names(of).length ? <Names label={label} of={of} /> : null);

const words = (key: string) => { const w = key.replace(/_/g, " "); return w.charAt(0).toUpperCase() + w.slice(1); };

/** Inputs by their own names. What no card has a place for ends up here, so an input can never go unseen. */
export function Others({ input }: { input: Input }) {
  return <>{Object.entries(input).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => {
    const said = text(v);
    return said.length > 60 || said.includes("\n") ? <Verbatim key={k} label={words(k)}>{said}</Verbatim> : <Field key={k} label={words(k)}>{said}</Field>;
  })}</>;
}
