import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev: `npm run dev` proxies /api to the read-only API on 8502. Prod: the API serves dist/ itself.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8502" } },
  build: { chunkSizeWarningLimit: 1200 },
});
