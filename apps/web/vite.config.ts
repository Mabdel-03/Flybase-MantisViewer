import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built SPA is served by the FastAPI process (StaticFiles) on Engaging, so
// there is one process behind one tunnel. In local dev, proxy /api and /viewer
// to the API dev server.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist" },
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/viewer": "http://127.0.0.1:8000",
    },
  },
});
