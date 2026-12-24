import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { defineConfig } from "vite";

// The city on its own address, with a pretend backend inside the page (see backend.ts). Only this Mac can open it.
const at = { host: "127.0.0.1", port: 5180, strictPort: true };
export default defineConfig({
  root: path.resolve(__dirname, ".."), publicDir: path.resolve(__dirname, "public"), plugins: [react(), tailwindcss()], resolve: { alias: { "@": path.resolve(__dirname, "../src") } },
  server: at, preview: at, worker: { format: "es" }, build: { outDir: path.resolve(__dirname, "dist"), rollupOptions: { input: path.resolve(__dirname, "index.html") }, emptyOutDir: true, chunkSizeWarningLimit: 2000 },
});
