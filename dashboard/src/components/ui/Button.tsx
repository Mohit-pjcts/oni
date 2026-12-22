import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Loader2 } from "lucide-react";

type Native = ButtonHTMLAttributes<HTMLButtonElement>;

/** primary: the one thing Oni is asking for. solid: the main action of a form. quiet: the rest. danger: cannot be undone. */
export const Button = forwardRef<HTMLButtonElement, Native & { kind?: "primary" | "solid" | "quiet" | "danger"; busy?: boolean }>(
  function Button({ kind = "quiet", busy, disabled, children, className = "", ...rest }, ref) {
    return (
      <button ref={ref} type="button" {...rest} className={`button ${className}`} data-kind={kind} disabled={disabled || busy} aria-busy={busy || undefined}>
        {busy && <Loader2 className="spin" aria-hidden />}{children}
      </button>
    );
  },
);

/** An icon always comes with words: they are its tooltip and what a screen reader says. */
export const IconButton = forwardRef<HTMLButtonElement, Native & { label: string; keys?: string; children: ReactNode }>(
  function IconButton({ label, keys, children, className = "", ...rest }, ref) {
    return <button ref={ref} type="button" aria-label={label} title={keys ? `${label} (${keys})` : label} {...rest} className={`icon-button ${className}`}>{children}</button>;
  },
);
