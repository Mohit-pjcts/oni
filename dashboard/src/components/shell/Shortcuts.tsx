import { Dialog } from "@/components/ui/Dialog";
import { Switch } from "@/components/ui/Field";
import { SHORTCUTS } from "@/lib/shortcuts";

export function Shortcuts({ onClose, single, onSingle }: { onClose: () => void; single: boolean; onSingle: (on: boolean) => void }) {
  return (
    <Dialog title="Keyboard shortcuts" onClose={onClose} width="52rem" testId="shortcuts">
      <Switch label="Single keys, like 1 for Chat and / to write" checked={single} onChange={(e) => onSingle(e.target.checked)} />
      <div className="shortcuts">
        {SHORTCUTS.map((g) => (
          <section key={g.group}>
            <h3>{g.group}</h3>
            <dl>{g.items.map((s) => <div key={s.what} data-off={(!single && !s.always) || undefined}><dt>{s.keys.map((k) => <kbd key={k}>{k}</kbd>)}</dt><dd>{s.what}</dd></div>)}</dl>
          </section>
        ))}
      </div>
    </Dialog>
  );
}
