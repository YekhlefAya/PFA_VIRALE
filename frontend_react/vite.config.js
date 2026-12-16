import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/health": "http://127.0.0.1:8088",
      "/stats": "http://127.0.0.1:8088",
      "/topics": "http://127.0.0.1:8088",
      "/live": "http://127.0.0.1:8088",
      "/predict": "http://127.0.0.1:8088",
    },
  },
});
