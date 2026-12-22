import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { plainError } from "@/components/ui/State";
import type { BoardPriority } from "@/lib/api";
import { PRIORITY } from "./BoardCard";

export interface TaskValue { title: string; description: string; priority: BoardPriority }

export function TaskForm({ title, yes, initial, onSubmit, onClose }: { title: string; yes: string; initial: TaskValue; onSubmit: (v: TaskValue) => Promise<void>; onClose: () => void }) {
  const [value, setValue] = useState(initial), [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const submit = async () => {
    setBusy(true); setError(null);
    try { await onSubmit({ ...value, title: value.title.trim() }); onClose(); } catch (e) { setError(plainError((e as Error).message)); setBusy(false); }
  };
  return (
    <Dialog title={title} onClose={onClose} testId="task-form">
      <form className="contents" onSubmit={(e) => { e.preventDefault(); if (value.title.trim() && !busy) void submit(); }}>
        <Field label="Title"><input data-autofocus required className="input" value={value.title} onChange={(e) => setValue({ ...value, title: e.target.value })} /></Field>
        <Field label="Details (optional)"><textarea rows={4} className="input" value={value.description} onChange={(e) => setValue({ ...value, description: e.target.value })} /></Field>
        <Field label="Priority"><select className="input" value={value.priority} onChange={(e) => setValue({ ...value, priority: e.target.value as BoardPriority })}>{Object.entries(PRIORITY).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></Field>
        {error && <p role="alert" className="text-alarm">{error}</p>}
        <div className="actions"><Button type="submit" kind="solid" busy={busy} disabled={!value.title.trim()}>{yes}</Button><Button onClick={onClose}>Cancel</Button></div>
      </form>
    </Dialog>
  );
}
