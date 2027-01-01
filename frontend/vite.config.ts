import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const BUILD_HASH = process.env.FPL_BUILD_HASH || `v4-${Date.now().toString(36)}`;

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  define: {
    __APP_BUILD_HASH__: JSON.stringify(BUILD_HASH),
  },
  esbuild:
    mode === "production"
      ? {
          pure: ["console.error", "console.debug", "console.log"],
        }
      : undefined,
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8001",
        changeOrigin: true,
      },
    },
  },
  build: {
    target: "es2022",
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/react") || id.includes("node_modules/react-dom") || id.includes("node_modules/react-router")) {
            return "vendor-react";
          }
          if (id.includes("node_modules/@tanstack/react-query")) {
            return "vendor-query";
          }
          if (id.includes("node_modules/@tabler/icons-react")) {
            return "vendor-icons";
          }
          return undefined;
        },
      },
    },
  },
}));
