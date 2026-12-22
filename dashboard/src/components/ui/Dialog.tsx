// Dialogs on the browser's own <dialog>: it keeps focus inside, makes the page behind it inert, closes on Escape and gives focus
// back to whatever opened it.
import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { X } from "lucide-react";
import { Button, IconButton } from "./Button";

export function Dialog({ title, onClose, children, width, className = "", testId, bare = false }: {
  title: string; onClose: () => void; children: ReactNode; width?: string; className?: string; testId?: string;
  /** No visible title row (the command palette): the title is still what a screen reader says. */
  bare?: boolean;
}) {
  const box = useRef<HTMLDialogElement>(null), id = useId();
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const back = document.activeElement as HTMLElement | null;
    el.showModal?.();
    const first = el.querySelector<HTMLElement>("[data-autofocus]") ?? el.querySelector<HTMLElement>(".dialog-body input, .dialog-body textarea, .dialog-body select, .dialog-body button");
    first?.focus();
    return () => { el.close?.(); if (back?.isConnected) back.focus(); };
  }, []);
  return (
    // A click on the veil lands on the <dialog> itself. Escape is the keyboard's way to do the same.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/click-events-have-key-events
    <dialog ref={box} className={`dialog ${className}`} style={width ? ({ "--dialog": width } as CSSProperties) : undefined} data-testid={testId}
            aria-labelledby={bare ? undefined : id} aria-label={bare ? title : undefined}
            onCancel={(e) => { e.preventDefault(); close.current(); }} onClick={(e) => { if (e.target === e.currentTarget) close.current(); }}>
      {!bare && <header className="dialog-head"><h2 id={id}>{title}</h2><IconButton label="Close" onClick={() => close.current()}><X aria-hidden /></IconButton></header>}
      {bare ? children : <div className="dialog-body">{children}</div>}
    </dialog>
  );
}

/** For what cannot be undone. Says what goes, and starts on the safe answer. */
export function Confirm({ title, children, yes, onYes, onClose }: { title: string; children: ReactNode; yes: string; onYes: () => Promise<unknown> | void; onClose: () => void }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const go = async () => {
    setBusy(true); setError(null);
    try { await onYes(); onClose(); } catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <Dialog title={title} onClose={onClose} width="28rem">
      <p>{children}</p>
      {error && <p role="alert" className="text-alarm">{error}</p>}
      <div className="actions"><Button kind="danger" busy={busy} onClick={() => void go()}>{yes}</Button><Button data-autofocus onClick={onClose}>Keep it</Button></div>
    </Dialog>
  );
}
