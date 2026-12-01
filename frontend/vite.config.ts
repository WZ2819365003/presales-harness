import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// 开发时 API 走本机 presales serve（127.0.0.1:8770）；构建产物由 API 直接托管。
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8770" } },
  build: { outDir: "dist", emptyOutDir: true },
  test: { environment: "node" },
});
