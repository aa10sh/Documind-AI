import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Proxies /api to FastAPI during local dev so HttpOnly SameSite=Lax cookies stay same-origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
});
