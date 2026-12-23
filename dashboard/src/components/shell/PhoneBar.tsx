// On a phone the places are at the bottom, under the thumb. The four used most, and the rest one tap away.
import { Illustration } from "@/components/ui/Illustration";
import { useState } from "react";
import type { Health } from "@/api";
import { Dialog } from "@/components/ui/Dialog";
import { PRIMARY, REST, type Tab } from "@/lib/places";
import { ThemeButton } from "./ThemeButton";
import { Usage } from "./Usage";

export function PhoneBar({ tab, onChange, health }: { tab: Tab; onChange: (t: Tab) => void; health: Health | null }) {
  const [more, setMore] = useState(false);
  const go = (t: Tab) => { setMore(false); onChange(t); };
  const folded = REST.find((p) => p.value === tab);
  return (
    <nav className="phonebar" aria-label="Places">
      {PRIMARY.map((p) => <button key={p.value} type="button" aria-current={tab === p.value ? "page" : undefined} onClick={() => go(p.value)}><Illustration name={p.value} /><span>{p.label}</span></button>)}
      <button type="button" aria-haspopup="dialog" aria-expanded={more} aria-current={folded ? "page" : undefined} onClick={() => setMore(true)}><Illustration name="more" /><span>More</span></button>
      {more && (
        <Dialog title="More" onClose={() => setMore(false)} className="sheet">
          <div className="sheet-places">
            {REST.map((p) => <button key={p.value} type="button" className="place" aria-current={tab === p.value ? "page" : undefined} onClick={() => go(p.value)}><Illustration name={p.value} />{p.label}</button>)}
          </div>
          <div className="sheet-end"><Usage health={health} onOpen={() => go("cost")} /><ThemeButton /></div>
        </Dialog>
      )}
    </nav>
  );
}
