/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/setupTests.ts"],
    // jsdom + CodeMirror/React Flow renders are CPU heavy; under parallel
    // workers single tests take several seconds, so the 5 s default is too tight.
    testTimeout: 30000,
    hookTimeout: 30000,
    maxWorkers: 4,
  },
});
