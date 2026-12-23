// Small two-colour objects for the chart and the places bar. All geometry is
// local, including the dark keyline so it reads on pale and dark terrain.
import type { ReactNode } from "react";

const ink = "#192e34", paper = "#fff9e7", red = "#ff7957", gold = "#ffce63";
const mint = "#80ddbc", blue = "#8ecafb", lilac = "#b8a6fd";

const drawings: Record<string, ReactNode> = {
  oni: <>
    <path fill={gold} d="M6 19Q2 13 5 4l10 9M34 19Q38 13 35 4L25 13"/>
    <path fill={red} d="M20 8C10 8 3 16 3 25c0 8 6 11 17 11s17-3 17-11C37 16 30 8 20 8Z"/>
    <rect x="8" y="17" width="24" height="13" rx="6.5" fill={ink}/>
    <path stroke={paper} strokeWidth="3.5" d="M15 22v3m10-3v3"/>
  </>,
  builtin: <>
    <rect x="3" y="6" width="34" height="29" rx="5" fill={mint}/>
    <rect x="3" y="6" width="34" height="26" rx="5" fill={ink}/>
    <path stroke={mint} strokeWidth="3" d="m10 13 6 6-6 6m10-1h8"/>
  </>,
  vault: <>
    <path fill={red} d="M4 8h9v26H4z"/><path fill={gold} d="M13 5h9v29h-9z"/>
    <path fill={blue} d="m22 11 8-2 6 23-8 2z"/>
    <path d="M5 15h7m2 12h7m3-10 7-2"/>
  </>,
  conversation: <>
    <path fill={lilac} d="M10 13h21q6 0 6 6v7q0 5-5 5v6l-9-6H10z"/>
    <path fill={paper} d="M9 5h15q6 0 6 6v8q0 6-6 6h-9l-8 6v-6q-4-1-4-6v-8q0-6 6-6Z"/>
    <path d="M10 13h13m-13 5h8"/>
  </>,
  misc: <>
    <circle cx="20" cy="31" r="5" fill={red}/>
    <path fill={gold} d="M17 8q3-9 6 0 8 2 8 13l4 6q1 2-2 2H7q-3 0-2-2l4-6q0-11 8-13Z"/>
    <path d="M15 18q0-4 3-5" stroke={paper} strokeWidth="3"/>
  </>,
  codex: <>
    <path fill={lilac} d="m20 2 16 9v18l-16 9-16-9V11Z"/>
    <path d="m13 16-4 4 4 4m14-8 4 4-4 4m-5-11-4 14" strokeWidth="2.8"/>
  </>,
  elevenlabs: <>
    <rect fill={red} x="12" y="3" width="16" height="24" rx="8"/>
    <path d="M6 19a14 13 0 0 0 28 0M20 32v4m-6 0h12M12 12h5m-5 5h5m6-5h5m-5 5h5"/>
  </>,
  runpod: <>
    <path fill={blue} d="M10 31a8 8 0 0 1 0-16 11 11 0 0 1 21 2 7 7 0 0 1-1 14Z"/>
    <path fill={gold} d="m21 15-8 11h6l-2 11 11-15h-7l3-7Z"/>
  </>,
  mac: <>
    <rect x="8" y="4" width="29" height="25" rx="4" fill={lilac}/>
    <rect x="3" y="11" width="28" height="24" rx="4" fill={paper}/>
    <path d="M3 18h28M8 14.5h.1m4 0h.1"/><path fill={mint} d="M8 23h8v7H8z"/><path d="M21 23h5m-5 5h3"/>
  </>,
  google: <>
    <path fill={red} d="M3 16 20 3l17 13v18H3Z"/>
    <path fill={paper} d="M8 20V8h24v12L20 30Z"/><path d="M14 14h12m-12 5h8"/>
    <path fill={red} d="m3 16 17 11 17-11v18H3Z"/><path d="m4 33 12-8m20 8-12-8"/>
  </>,
  board: <>
    <rect x="3" y="5" width="34" height="30" rx="4" fill={paper}/>
    <rect x="8" y="11" width="6" height="17" rx="2" fill={red}/>
    <rect x="17" y="11" width="6" height="10" rx="2" fill={gold}/>
    <rect x="26" y="11" width="6" height="14" rx="2" fill={mint}/>
  </>,
  schedule: <>
    <rect x="4" y="7" width="32" height="29" rx="5" fill={paper}/>
    <path fill={red} d="M4 16v-5q0-4 5-4h22q5 0 5 4v5Z"/>
    <path d="M12 4v6m16-6v6M12 22h2m5 0h2m5 0h2m-16 7h2m5 0h2" strokeWidth="3"/>
  </>,
  task: <>
    <path fill={red} d="M4 15Q1 3 14 4ZM26 4q13-1 10 11Z"/>
    <path d="m11 31-4 5m22-5 4 5"/><circle cx="20" cy="21" r="14" fill={gold}/>
    <path d="M20 12v10l6 3" strokeWidth="3"/>
  </>,
  stage: <>
    <path fill={paper} d="M16 25h8l2 10H14Z"/><path d="M10 35h20"/>
    <rect x="3" y="5" width="34" height="24" rx="4" fill={blue}/>
    <path fill={mint} d="m3 24 10-10 7 7 5-4 12 8q0 4-4 4H7q-4 0-4-5Z"/>
    <circle cx="27" cy="12" r="3" fill={gold}/>
  </>,
  phone: <g transform="rotate(10 20 20)">
    <rect x="9" y="3" width="22" height="34" rx="5" fill={mint}/>
    <path d="M17 7h6m-6 26h6"/><path fill={paper} d="m14 20 6-7 6 7-6 7Z"/>
  </g>,
  runpod_volume: <>
    <path fill={gold} d="M3 31V9q0-3 3-3h9l4 5h14v20Z"/>
    <path fill={paper} d="M9 14h21v11H9Z"/>
    <path fill={gold} d="M3 33 7 18h31l-4 15Z"/><path d="M12 23h9"/>
  </>,
  researcher: <>
    <circle fill={blue} cx="20" cy="20" r="17"/><ellipse cx="20" cy="20" rx="8" ry="17"/>
    <path d="M4 20h32M7 10q13 6 26 0M7 30q13-6 26 0"/>
  </>,
  map: <>
    <path fill={mint} d="m3 9 11-5 12 5 11-5v27l-11 5-12-5-11 5Z"/>
    <path fill={paper} d="M14 4v27l12 5V9Z"/>
    <path d="m8 25 11-9 6 8 7-8" strokeDasharray="3 4"/>
  </>,
  more: <>{[10, 24].map((x) => [10, 24].map((y) =>
    <rect key={x+y*40} x={x-3} y={y-3} width="11" height="11" rx="3" fill={x === y ? gold : paper}/>))}</>,
};

const aliases: Record<string, string> = { chat: "conversation", calendar: "schedule", journal: "vault", background: "misc", automations: "task", media: "stage", cost: "runpod" };

export function Illustration({ name }: { name: string }) {
  return <svg className="illustration" aria-hidden="true" viewBox="0 0 40 40" fill="none" stroke={ink}
    strokeWidth="2.3" strokeLinejoin="round" strokeLinecap="round">
    {drawings[aliases[name] ?? name] ?? drawings.more}
  </svg>;
}
