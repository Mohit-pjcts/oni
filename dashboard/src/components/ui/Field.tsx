import type { InputHTMLAttributes, ReactNode } from "react";

/** A label, its control, and at most one line of help. */
export function Field({ label, help, children, className = "" }: { label: ReactNode; help?: ReactNode; children: ReactNode; className?: string }) {
  return <label className={`field ${className}`}><span>{label}</span>{children}{help && <small>{help}</small>}</label>;
}

export function Switch({ label, ...rest }: { label: ReactNode } & Omit<InputHTMLAttributes<HTMLInputElement>, "type">) {
  return <label className="switch"><input type="checkbox" role="switch" {...rest} /><span>{label}</span></label>;
}
