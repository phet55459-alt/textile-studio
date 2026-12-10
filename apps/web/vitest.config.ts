import path from "node:path";

import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "."),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    // The workflow tests render whole multi-step screens in jsdom. Alone they
    // finish in about 1-4 s, but with every file running in parallel on a busy
    // machine the longest reached 5.7 s, past Vitest's 5 s default.
    // 15 s keeps a real hang failing fast without timing out a slow-but-correct run.
    testTimeout: 15_000,
  },
});
