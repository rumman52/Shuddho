import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { livePilotSettings } from "./scripts/live-pilot.mjs";

// Set the three public Vite values before it loads its build environment.
// This affects only this bundler process, never the hosting project's values.
Object.assign(process.env, livePilotSettings(process.env, process.env));

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@shared": fileURLToPath(new URL("../../shared", import.meta.url))
    }
  },
  server: {
    port: 5173,
    proxy: {
      "/backend": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: path => path.replace(/^\/backend/, ""),
      },
    },
  }
});
