import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// ADR-18：Vite + React + TS 静态 SPA，生产构建产物由 FastAPI 单进程托管。
// 开发态 `pnpm dev` 把 /api 代理到控制进程；端口默认 8765，可通过 TRACEPROOF_PORT 覆盖
// （scripts/dev.py 在 8765 被占用时会自动顺延，并把实际端口传进来）。
const apiPort = process.env.TRACEPROOF_PORT || '8765'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${apiPort}`,
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: true,
  },
})
