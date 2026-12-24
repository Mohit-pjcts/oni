// The city's colours by day (Stone) and by night (Graphite).
export interface Look {
  dark: boolean; back: string; land: string; street: string; pave: string; house: string; house2: string; tower: string; window: string; lit: string;
  water: string; hill: string; far: string; tree: string; bridge: string; ripple: string; lawn: string; oni: string; point: string; link: string;
  car: string; train: string; pane: string; tail: string; sky: string; bounce: string; sky_: number; sun: string; sun_: number;
}
export const DAY: Look = {
  dark: false, back: "#f4f1ea", land: "#e3ddd0", street: "#d5cdbd", pave: "#ece7dc", house: "#f3ebdd", house2: "#dccfb9", tower: "#f8f2e7", window: "#77706a", lit: "#77706a",
  water: "#c6dbe6", hill: "#dcd8c6", far: "#e6e0d4", tree: "#a9b494", bridge: "#8f867a", ripple: "#e9f1f4", lawn: "#c3c9ab", oni: "#970054", point: "#24231f", link: "#514c44",
  car: "#5f5a53", train: "#f7f8f8", pane: "#4d5256", tail: "#5f5a53",
  sky: "#ffffff", bounce: "#d9cfbd", sky_: 2.02, sun: "#fff1dc", sun_: 1.7,
};
export const NIGHT: Look = {
  dark: true, back: "#141516", land: "#1d1f21", street: "#2b2e31", pave: "#1f2224", house: "#5a5c5f", house2: "#47494c", tower: "#6b6d71", window: "#1b1d1f", lit: "#ffedc9",
  water: "#121a21", hill: "#25292a", far: "#2a2d30", tree: "#2f3832", bridge: "#8a8f95", ripple: "#2b3742", lawn: "#28312a", oni: "#ff80bc", point: "#f3f2ed", link: "#bfc1c4",
  car: "#2f3235", train: "#a7abb0", pane: "#e0cda6", tail: "#c9472f",
  sky: "#e2e4e8", bounce: "#3d3e41", sky_: 1.75, sun: "#e4e8ee", sun_: 1.35,
};
