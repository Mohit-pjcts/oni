import { availableParallelism } from "node:os";
import { defineConfig } from "vitest/config";

// The browser tests (npm run test:browser): the built dashboard in real Chrome, against the demo stack's real backend. Each file
// starts a stack of its own on its own ports, so the files run side by side, one for every two
// processors; the tests in one file share theirs, in order. GitHub's machine is small and draws without graphics hardware: more time there.
export default defineConfig({ test: { environment: "node", include: ["e2e/**/*.test.ts"], testTimeout: process.env.CI ? 90_000 : 40_000, hookTimeout: 60_000, maxWorkers: Math.min(4, Math.max(1, Math.floor(availableParallelism() / 2))) } });
