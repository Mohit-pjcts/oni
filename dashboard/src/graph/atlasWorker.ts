// Lays out the map off the main thread, so opening a large Vault never holds up the conversation.
import { layoutNotes, type AtlasInput } from "./atlas";

self.onmessage = (e: MessageEvent<AtlasInput>) => {
  const xy = layoutNotes(e.data);
  (self as unknown as Worker).postMessage(xy, [xy.buffer]);
};
