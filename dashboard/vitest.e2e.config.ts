import { defineConfig } from "vitest/config";

// The browser tests (npm run test:browser): the built dashboard in real Chrome, against the demo stack's real backend. Each file
// starts a stack of its own on its own ports, so the files run side by side; the tests in one file share theirs, in order.
export default defineConfig({ test: { environment: "node", include: ["e2e/**/*.test.ts"], testTimeout: 40_000, hookTimeout: 60_000, maxWorkers: 4 } });
