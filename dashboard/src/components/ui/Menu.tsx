// A list that opens from a button. Arrow keys move, Enter picks, Escape closes and returns to the button. It is drawn over
// everything (inside the open dialog, if there is one), so a scrolling column never cuts it off.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { createPortal } from "react-dom";
import { Check } from "lucide-react";

export interface MenuItem { key: string; label: ReactNode; icon?: ReactNode; selected?: boolean; danger?: boolean; disabled?: boolean; onSelect: () => void; ruleAbove?: boolean }
export interface MenuTrigger { ref: Ref<HTMLButtonElement>; "aria-haspopup": "menu"; "aria-expanded": boolean; onClick: () => void; onKeyDown: (e: React.KeyboardEvent) => void }

export function Menu({ label, items, trigger, testId }: { label: string; items: MenuItem[]; trigger: (props: MenuTrigger) => ReactNode; testId?: string }) {
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null), list = useRef<HTMLDivElement>(null);
  const close = (refocus: boolean) => { setOpen(false); if (refocus) button.current?.focus(); };

  useLayoutEffect(() => {
    const el = list.current, from = button.current?.getBoundingClientRect();
    if (!open || !el || !from) return;
    const below = window.innerHeight - from.bottom - 12, above = from.top - 12, up = below < Math.min(el.scrollHeight, 320) && above > below;
    el.style.maxHeight = `${Math.max(120, Math.min(480, up ? above : below))}px`;
    el.style.left = `${Math.max(8, Math.min(from.left, window.innerWidth - el.offsetWidth - 8))}px`;
    if (up) el.style.bottom = `${window.innerHeight - from.top + 6}px`; else el.style.top = `${from.bottom + 6}px`;
    (el.querySelector<HTMLElement>("[aria-checked=true]") ?? el.querySelector<HTMLElement>("[role^=menuitem]"))?.focus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { const t = e.target as Node; if (!list.current?.contains(t) && !button.current?.contains(t)) setOpen(false); };
    const drop = () => setOpen(false);
    window.addEventListener("pointerdown", away); window.addEventListener("scroll", away, true); window.addEventListener("resize", drop);
    return () => { window.removeEventListener("pointerdown", away); window.removeEventListener("scroll", away, true); window.removeEventListener("resize", drop); };
  }, [open]);

  const onKeys = (e: React.KeyboardEvent) => {
    const all = [...(list.current?.querySelectorAll<HTMLElement>("[role^=menuitem]:not(:disabled)") ?? [])], at = all.indexOf(document.activeElement as HTMLElement);
    const go = (i: number) => { e.preventDefault(); all[(i + all.length) % all.length]?.focus(); };
    e.stopPropagation();
    if (e.key === "ArrowDown") go(at + 1);
    else if (e.key === "ArrowUp") go(at - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(all.length - 1);
    else if (e.key === "Escape") { e.preventDefault(); close(true); }
    else if (e.key === "Tab") close(true);
    else if (e.key.length === 1 && /\S/.test(e.key)) {
      const next = [...all.slice(at + 1), ...all.slice(0, at + 1)].find((x) => x.textContent?.trim().toLowerCase().startsWith(e.key.toLowerCase()));
      if (next) { e.preventDefault(); next.focus(); }
    }
  };

  const checks = items.some((i) => i.selected !== undefined);
  return (
    <>
      {trigger({ ref: button, "aria-haspopup": "menu", "aria-expanded": open, onClick: () => setOpen((o) => !o), onKeyDown: (e) => { if (e.key === "ArrowDown" && !open) { e.preventDefault(); setOpen(true); } } })}
      {open && createPortal(
        <div ref={list} role="menu" tabIndex={-1} aria-label={label} className="menu" data-testid={testId} onKeyDown={onKeys}>
          {items.map((i) => (
            <div key={i.key} role="none">
              {i.ruleAbove && <hr />}
              <button type="button" tabIndex={-1} role={checks && i.selected !== undefined ? "menuitemradio" : "menuitem"} aria-checked={checks ? i.selected : undefined}
                      data-danger={i.danger || undefined} disabled={i.disabled} onClick={() => { close(true); i.onSelect(); }}>
                {i.icon}<span>{i.label}</span>{i.selected && <Check aria-hidden />}
              </button>
            </div>
          ))}
        </div>, button.current?.closest("dialog") ?? document.body)}
    </>
  );
}
