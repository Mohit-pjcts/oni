// Lays out the map and draws its relief off the main thread, so opening a large Vault never holds up the conversation.
import { survey, type Survey } from "./atlas";

self.onmessage = (e: MessageEvent<Survey>) => {
  const { xy, relief } = survey(e.data);
  (self as unknown as Worker).postMessage({ xy, relief }, [xy.buffer, ...relief.levels.flatMap((rings) => rings.map((r) => r.buffer))]);
};
