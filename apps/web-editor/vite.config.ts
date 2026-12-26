import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  // Only the boolean is compiled into the page. A local Render .env is never read.
  define: {
    "import.meta.env.RUKH_TEMPORARY_CHAT": JSON.stringify(
      process.env.VERCEL === "1" && Boolean(process.env.DEEPSEEK_API_KEY?.trim()),
    ),
  },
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
