import { defineConfig } from "vitest/config";

// The browser tests (npm run test:browser): the built dashboard in real Chrome, against the demo stack's real backend.
export default defineConfig({ test: { environment: "node", include: ["e2e/**/*.test.ts"], testTimeout: 40_000, hookTimeout: 60_000, fileParallelism: false } });
