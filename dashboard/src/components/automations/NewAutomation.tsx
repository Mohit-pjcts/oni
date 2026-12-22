import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { plainError } from "@/components/ui/State";
import type { NewAutomation as Body } from "@/api";
import { clockHour, HOURS } from "@/components/Background";
import { useRemembered } from "@/lib/remember";

const BLANK = { name: "", goal: "", hour: "8", tool: "", to: "" };

/** A new automation. Being allowed to send without asking is a separate, spelled-out choice, and only ever to the people named. */
export function NewAutomation({ onCreate, onClose }: { onCreate: (a: Body) => Promise<void>; onClose: () => void }) {
  const [form, setForm] = useRemembered("oni-new-automation", BLANK);
  const [busy, setBusy] = useState(false), [error, setError] = useState<string | null>(null);
  const recipients = form.to.split(/[,;\n]/).map((x) => x.trim()).filter(Boolean), ready = form.name.trim() && form.goal.trim() && (!form.tool || recipients.length > 0);
  const submit = async () => {
    setBusy(true); setError(null);
    try {
      await onCreate({ name: form.name.trim(), goal: form.goal.trim(), hour: form.hour === "" ? null : Number(form.hour), pre_approved: form.tool ? [{ tool: form.tool, recipients }] : [] });
      setForm(BLANK); onClose();
    } catch (e) { setError(plainError((e as Error).message)); setBusy(false); }
  };
  return (
    <Dialog title="New automation" width="40rem" onClose={onClose} testId="automation-form">
      <form className="contents" onSubmit={(e) => { e.preventDefault(); if (ready && !busy) void submit(); }}>
        <Field label="Name"><input data-autofocus required className="input" placeholder="Morning tide check" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
        <Field label="What Oni should do" help="Write it as you would ask in Chat."><textarea required rows={4} className="input" value={form.goal} onChange={(e) => setForm({ ...form, goal: e.target.value })} /></Field>
        <Field label="When (HKT)"><select className="input" value={form.hour} onChange={(e) => setForm({ ...form, hour: e.target.value })}><option value="">Only when I press Run</option>{HOURS.map((h) => <option key={h} value={h}>Every day at {clockHour(h)}</option>)}</select></Field>
        <Field label="May it send something without asking you?" help={form.tool ? "It runs with nobody watching. If it reads an email or a web page first, it has to ask you after all." : "Anything it wants to send will wait for your answer."}>
          <select className="input" value={form.tool} onChange={(e) => setForm({ ...form, tool: e.target.value })}><option value="">No, it asks first</option><option value="send_imessage">Yes, a message to the people below</option><option value="send_email">Yes, an email to the people below</option></select>
        </Field>
        {form.tool && <Field label={form.tool === "send_email" ? "Exact email addresses" : "Exact phone numbers or addresses"} help="Separate several with commas. Nobody else can be written to without asking."><input className="input" required value={form.to} onChange={(e) => setForm({ ...form, to: e.target.value })} /></Field>}
        {error && <p role="alert" className="text-alarm">{error}</p>}
        <div className="actions"><Button type="submit" kind="solid" busy={busy} disabled={!ready}>Create automation</Button><Button onClick={onClose}>Cancel</Button></div>
      </form>
    </Dialog>
  );
}
