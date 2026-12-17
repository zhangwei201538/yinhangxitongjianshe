// @vitest-environment node
import { describe, expect, it } from 'vitest'
import viteConfig from '../vite.config'

type ProxyEntry = Record<string, unknown> & { changeOrigin?: boolean; ws?: boolean }
type ResolvedConfig = { base?: string; server?: { proxy?: Record<string, ProxyEntry> } }

const resolveConfig = viteConfig as unknown as (env: { command: 'build' | 'serve'; mode: string }) => ResolvedConfig
const buildConfig = resolveConfig({ command: 'build', mode: 'production' })
const serveConfig = resolveConfig({ command: 'serve', mode: 'development' })
const proxy = serveConfig.server?.proxy

describe('vite base for build and dev', () => {
  it('keeps /static/ for production builds', () => {
    expect(buildConfig.base).toBe('/static/')
  })

  it('uses / in dev so history-mode routes can be refreshed', () => {
    expect(serveConfig.base).toBe('/')
  })
})

describe('vite dev proxy', () => {
  it('proxies API, WebSocket, health and metrics', () => {
    expect(proxy).toBeDefined()
    for (const prefix of ['/api', '/ws', '/health', '/metrics']) {
      expect(proxy?.[prefix]).toBeDefined()
    }
  })

  it('does not rewrite Host for HTTP proxies (same-origin refresh/logout)', () => {
    for (const prefix of ['/api', '/health', '/metrics']) {
      expect(proxy?.[prefix]?.changeOrigin).toBeFalsy()
    }
  })

  it('keeps WebSocket proxying enabled', () => {
    expect(proxy?.['/ws']?.ws).toBe(true)
    // The live log stream is under /api/v1/observability/ws/logs, so the /api
    // entry also needs an Upgrade handler.
    expect(proxy?.['/api']?.ws).toBe(true)
  })
})
