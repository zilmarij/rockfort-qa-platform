import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The browser calls /api/... on the same origin; Vite forwards it to FastAPI.
// Locally the API is on localhost:8000; inside Docker Compose it is the "api" service.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": { target: process.env.API_PROXY_TARGET ?? "http://localhost:8000", changeOrigin: true } },
  },
});
