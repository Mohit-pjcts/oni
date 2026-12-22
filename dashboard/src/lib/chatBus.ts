// How the rest of the window reaches the conversation: the palette, a shortcut, a territory on the map.
export type ChatCommand = { do: "compose"; text?: string } | { do: "search" } | { do: "space"; id: string } | { do: "spaces" };

const listeners = new Set<(c: ChatCommand) => void>();
export const chatBus = {
  send(c: ChatCommand) { listeners.forEach((f) => f(c)); },
  on(f: (c: ChatCommand) => void) { listeners.add(f); return () => { listeners.delete(f); }; },
};
