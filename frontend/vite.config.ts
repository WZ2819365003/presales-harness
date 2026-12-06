import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// 开发时 API 走本机 presales serve（127.0.0.1:8770）；构建产物由 API 直接托管。
// 看 Mac mini 上的任务：PRESALES_API 指向经 SSH 转发的 Mini API。
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  server: { port: 5173, proxy: Object.fromEntries(["/api", "/mcp"].map((p) => [p, process.env.PRESALES_API ?? "http://127.0.0.1:8770"])) },
  // 演示页（React Flow + 动效）单独成包约 500 kB，按需加载，主包不受影响
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 600 },
  test: { environment: "node" },
});
