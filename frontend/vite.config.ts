import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath, URL } from 'node:url'

const VALID_APPS = new Set(['aam', 'dev-release', 'release-audit', 'infra', 'obs', 'itsm'])

// Production builds are served by each subsystem's FastAPI backend under /static/.
// Each app has its own root under frontend/apps/<app>/ and builds to frontend/dist/<app>/.
export default defineConfig(({ command }) => {
  const rawApp = (process.env.APP || 'aam').trim()
  const appName = VALID_APPS.has(rawApp) ? rawApp : 'aam'
  const apiTarget = process.env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8000'
  const wsTarget = apiTarget.replace(/^http/, 'ws')
  return {
    root: fileURLToPath(new URL(`./apps/${appName}`, import.meta.url)),
    envDir: fileURLToPath(new URL('.', import.meta.url)),
    publicDir: false,
    plugins: [vue()],
    base: command === 'build' ? '/static/' : '/',
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    build: {
      outDir: fileURLToPath(new URL(`./dist/${appName}`, import.meta.url)),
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
            return undefined
          },
        },
      },
    },
    server: {
      port: 5173,
      proxy: {
        '/api': { target: apiTarget, ws: true },
        '/ws': { target: wsTarget, ws: true },
        '/health': { target: apiTarget },
        '/metrics': { target: apiTarget },
      },
    },
  }
})
