import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react-swc"
import { defineConfig } from "vite"

// https://vitejs.dev/config/
export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5174,
    strictPort: true,
    proxy: { "/api": "http://127.0.0.1:8001" },
  },
  build: {
    outDir: "../backend/app/frontend",
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          const normalized = id.replace(/\\/g, "/")
          if (
            normalized.includes("node_modules/react/") ||
            normalized.includes("node_modules/react-dom/") ||
            normalized.includes("node_modules/scheduler/")
          ) {
            return "vendor-react"
          }
          if (normalized.includes("node_modules/@tanstack/")) {
            return "vendor-tanstack"
          }
          if (normalized.includes("node_modules/@radix-ui/")) {
            return "vendor-radix"
          }
          if (normalized.includes("node_modules/lucide-react/")) {
            return "vendor-lucide"
          }
          if (normalized.includes("node_modules/axios/")) {
            return "vendor-http"
          }
        },
      },
    },
  },
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  plugins: [
    react(),
    tailwindcss(),
  ],
})
