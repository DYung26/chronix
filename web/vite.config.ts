import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    outDir: path.resolve(__dirname, "../chronix/web/dist"),
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    port: 5173,
    allowedHosts: ["ubuntu-s-1vcpu-1gb-sfo3-01.tail2e27e5.ts.net"],
    proxy: {
      "/api": "http://127.0.0.1:8766",
      "/healthz": "http://127.0.0.1:8766",
    },
  },
});
