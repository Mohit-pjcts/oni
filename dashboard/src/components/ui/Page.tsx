import { PLACES } from "@/lib/places";
import { Illustration } from "./Illustration";
import type { ReactNode } from "react";

/** A tab's frame: its name, one line that says something true about it now, its actions, and the content. Every page starts at the same edge. */
export function Page({ title, line, actions, fill = false, children }: {
  title: string; line?: ReactNode; actions?: ReactNode;
  /** The content manages its own scrolling (the board, the month). */
  fill?: boolean; children: ReactNode;
}) {
  const place = PLACES.find((p) => p.label === title);
  return (
    <div className="page-frame" data-fill={fill || undefined}>
      <header className="page-head"><div><h1>{place && <Illustration name={place.value} />}{title}</h1>{line && <p>{line}</p>}</div>{actions && <div className="actions">{actions}</div>}</header>
      {children}
    </div>
  );
}
