// Runs the one-off layout off the main thread so opening a 500+ note graph never janks the UI.
import { runLayout, type LayoutInput } from "./layout";

self.onmessage = (e: MessageEvent<LayoutInput>) => {
  const xy = runLayout(e.data);
  (self as unknown as Worker).postMessage(xy, [xy.buffer]);
};
