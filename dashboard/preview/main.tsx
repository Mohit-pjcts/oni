// The city preview: the real app on a pretend backend, with buttons for three made-up messages and a meter for the frames.
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import App from "@/App";
import { CityView } from "@/city/CityView";
import { ThemeProvider, useTheme } from "@/lib/theme";
import { UiScale } from "@/lib/uiScale";
import "@/styles/base.css";
import "@/styles/ui.css";
import "@/styles/shell.css";
import "@/styles/chat.css";
import "@/styles/pages.css";
import "@/styles/city.css";
import { pretend, type Story } from "./backend";
import { load } from "./data";
import "./preview.css";

const params = new URLSearchParams(location.search), madeUp = params.get("names") === "made-up", { data, real } = await load(madeUp), { play } = pretend(data);

// Every frame of every flight, for the meter and for the measuring script.
const meter = { flight: [] as number[], drawn: 0, last: null as { n: number; p95: number; worst: number } | null };
Object.assign(window, { cityMeter: meter, cityPlay: play });
const create = CityView.create;
CityView.create = (...a) => { const v = create(...a); Object.assign(window, { city: v }); let was = false; v.onFrame = (ms, flying) => { meter.drawn++; if (flying) meter.flight.push(ms); else if (was && meter.flight.length > 12) { const s = meter.flight.slice(1).sort((x, y) => x - y); meter.last = { n: s.length, p95: s[Math.floor(s.length * 0.95)], worst: s.at(-1)! }; meter.flight = []; } was = flying; }; return v; };

function Bench() {
  const { resolvedTheme, setTheme } = useTheme(), [busy, setBusy] = useState(false), [text, setText] = useState("");
  useEffect(() => { let before = 0; const t = setInterval(() => { const n = meter.drawn - before; before = meter.drawn; setText(`${n ? `${n} frames a second` : "Asleep, nothing is drawn"}${meter.last ? `. Last flight: 95% of frames within ${meter.last.p95.toFixed(1)} ms` : ""}`); }, 1000); return () => clearInterval(t); }, []);
  const go = (s: Story) => async () => { setBusy(true); try { await play(s); } finally { setBusy(false); } };
  return (
    <div className="bench">
      <strong>Preview</strong>
      <button type="button" disabled={busy} onClick={go("slow")}>Slow message</button><button type="button" disabled={busy} onClick={go("burst")}>Ten quick steps</button><button type="button" disabled={busy} onClick={go("asking")}>Ends in a question</button>
      <button type="button" onClick={() => setTheme(resolvedTheme === "dark" ? "light" : "dark")}>{resolvedTheme === "dark" ? "Light" : "Dark"}</button>
      {(real || madeUp) && <a href={madeUp ? "/preview/" : "/preview/?names=made-up"}>{madeUp ? "Real names" : "Made-up names"}</a>}
      <span>{text}</span>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<ThemeProvider><UiScale><App />{!params.has("clean") && <Bench />}</UiScale></ThemeProvider>);
