import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In local dev, proxy platform API, viewer session endpoints, and live cellxgene
// reverse-proxy paths (/cxg, /static, /flybase-ui) to the FastAPI server.
const apiPort = process.env.FLYBASE_API_PORT || process.env.VITE_API_PORT || "8000";
const apiTarget = process.env.VITE_API_TARGET || `http://127.0.0.1:${apiPort}`;

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist" },
  server: {
    proxy: {
      "/api": apiTarget,
      "/viewer": apiTarget,
      "/cxg": apiTarget,
      "/cxgapi": apiTarget,
      "/static": apiTarget,
      "/flybase-ui": apiTarget,
    },
  },
});

