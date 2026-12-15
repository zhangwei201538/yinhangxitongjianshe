import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

// Production builds are served by FastAPI under /static/. The Vite dev server
// uses base '/' so history-mode routes (/dashboard, /alerts, ...) have an SPA
// fallback and can be refreshed; dev traffic is still proxied to the backend.
export default defineConfig(({ command }) => ({
  plugins: [vue()],
  base: command === 'build' ? '/static/' : '/',
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
    target: 'es2020',
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined
          if (id.includes('node_modules/echarts') || id.includes('node_modules/zrender')) {
            return 'vendor-echarts'
          }
          if (id.includes('node_modules/@xterm')) return 'vendor-xterm'
          if (
            id.includes('node_modules/@vue/') ||
            id.includes('node_modules/vue/') ||
            id.includes('node_modules/vue-router/') ||
            id.includes('node_modules/pinia/')
          ) {
            return 'vendor-vue'
          }
          return 'vendor'
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // Never set changeOrigin here: the backend's refresh/logout same-origin
      // check compares the browser Origin with the Host header. Rewriting Host
      // to 127.0.0.1:8000 while Origin stays localhost:5173 makes dev-mode
      // refresh/logout fail with 403.
      // ws: true is required because the live log stream lives under
      // /api/v1/observability/ws/logs and its Upgrade request must be forwarded
      // by this proxy entry (it does not match the /ws prefix).
      '/api': { target: 'http://127.0.0.1:8000', ws: true },
      '/ws': { target: 'ws://127.0.0.1:8000', ws: true },
      '/health': { target: 'http://127.0.0.1:8000' },
      '/metrics': { target: 'http://127.0.0.1:8000' },
    },
  },
}))
