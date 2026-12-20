// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { api, setAccessToken } from '@/api/client'
import SshView from '@/views/SshView.vue'

const h = vi.hoisted(() => {
  const assets = [
    {
      id: 10,
      hostname: 'dev-app-10',
      ip: '10.20.0.10',
      port: 22,
      ssh_user: 'root',
      auth_type: 'password',
      group_name: 'dev-group',
      region: '',
      os_info: '',
      cpu_cores: 4,
      memory_gb: 8,
      disk_gb: 100,
      tags: ['dev'],
      status: 'online',
      cpu_usage: 0,
      mem_usage: 0,
      disk_usage: 0,
      disk_io_mbps: 0,
      net_in_kbps: 0,
      net_out_kbps: 0,
      load_avg: 0,
      services: {},
      description: '',
      last_heartbeat: null,
      created_at: null,
    },
    {
      id: 20,
      hostname: 'prod-db-20',
      ip: '10.99.0.20',
      port: 22,
      ssh_user: 'root',
      auth_type: 'password',
      group_name: '生产核心',
      region: '',
      os_info: '',
      cpu_cores: 16,
      memory_gb: 64,
      disk_gb: 500,
      tags: ['prod'],
      status: 'online',
      cpu_usage: 0,
      mem_usage: 0,
      disk_usage: 0,
      disk_io_mbps: 0,
      net_in_kbps: 0,
      net_out_kbps: 0,
      load_avg: 0,
      services: {},
      description: '',
      last_heartbeat: null,
      created_at: null,
    },
  ]
  return { assets, openWs: vi.fn(), confirmDialog: vi.fn(async () => true), notify: vi.fn(), writes: [] as string[] }
})

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ user: { username: 'ops1', role: 'admin' }, isOperator: true, isAdmin: true }),
}))
vi.mock('@/stores/cmdb', () => ({
  useCmdbStore: () => ({ allAssets: h.assets, loadAllAssets: vi.fn(async () => {}) }),
}))
vi.mock('@/stores/ui', () => ({
  useUiStore: () => ({ notify: h.notify, confirmDialog: h.confirmDialog }),
}))
vi.mock('@xterm/xterm', () => ({
  Terminal: class {
    cols = 80
    rows = 24
    loadAddon(): void {}
    open(): void {}
    onData(): { dispose: () => void } {
      return { dispose: () => {} }
    }
    onResize(): { dispose: () => void } {
      return { dispose: () => {} }
    }
    reset(): void {}
    write(chunk: string): void {
      h.writes.push(String(chunk))
    }
    clear(): void {}
    focus(): void {}
    dispose(): void {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
  },
}))

class FakeWs {
  static OPEN = 1
  static lastUrl = ''
  static lastInstance: FakeWs | null = null
  url: string
  readyState = 1
  onopen: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onclose: ((event: CloseEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  close = vi.fn()
  send = vi.fn()
  private openListeners: Array<() => void> = []

  constructor(url = 'ws://localhost/ws/ssh/10') {
    this.url = url
    FakeWs.lastUrl = url
    FakeWs.lastInstance = this
  }

  addEventListener(event: string, listener: () => void): void {
    if (event === 'open') this.openListeners.push(listener)
  }

  triggerOpen(): void {
    this.openListeners.forEach((fn) => fn())
    this.onopen?.(new Event('open'))
  }
}

describe('A-26 Web SSH workbench upgrade', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.useFakeTimers()
    vi.stubGlobal('WebSocket', FakeWs)
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe(): void {}
        disconnect(): void {}
      },
    )
    setAccessToken('test-token')
    h.notify.mockReset()
    h.writes.length = 0
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    setAccessToken('')
  })

  it('sends dual-control approval token in first WS frame instead of URL query', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ ticket: 'ws-t-1' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )

    const ws = (await api.openWs('/ws/ssh/20', { dualControlToken: 'aam_dc_secret_token_123' })) as unknown as FakeWs
    expect(FakeWs.lastUrl).not.toContain('aam_dc_secret_token_123')
    expect(FakeWs.lastUrl).toContain('ticket=ws-t-1')
    expect(ws.send).not.toHaveBeenCalled()

    ws.triggerOpen()
    expect(ws.send).toHaveBeenCalledTimes(1)
    expect(JSON.parse(ws.send.mock.calls[0][0])).toEqual({
      type: 'auth',
      dual_control_token: 'aam_dc_secret_token_123',
    })
  })

  it('keeps first tab connected when opening a second host in a new tab and blocks reconnect on 4410', async () => {
    const ws1 = new FakeWs()
    const ws2 = new FakeWs()
    const openWsSpy = vi
      .spyOn(api, 'openWs')
      .mockResolvedValueOnce(ws1 as unknown as WebSocket)
      .mockResolvedValueOnce(ws2 as unknown as WebSocket)

    const wrapper = mount(SshView, {
      global: {
        stubs: {
          DualControlModal: { template: '<div v-if="open" data-testid="dual-control-stub" />', props: ['open'] },
        },
      },
    })
    await flushPromises()

    await wrapper.find('button[aria-label="连接到 dev-app-10"]').trigger('click')
    await flushPromises()
    ws1.triggerOpen()
    await flushPromises()

    // Open prod host in a new tab -> must trigger DualControlModal without closing ws1
    await wrapper.get('[data-testid="ssh-new-tab-20"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="dual-control-stub"]').exists()).toBe(true)
    expect(ws1.close).not.toHaveBeenCalled()

    // Simulate server 4410 revocation on ws1 -> must NOT schedule auto-reconnect
    ws1.onclose?.({ code: 4410 } as unknown as CloseEvent)
    await flushPromises()
    vi.advanceTimersByTime(30_000)
    await flushPromises()
    expect(openWsSpy).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('inserts snippet command without trailing carriage return', async () => {
    const ws1 = new FakeWs()
    vi.spyOn(api, 'openWs').mockResolvedValueOnce(ws1 as unknown as WebSocket)

    const wrapper = mount(SshView)
    await flushPromises()
    await wrapper.find('button[aria-label="连接到 dev-app-10"]').trigger('click')
    await flushPromises()
    ws1.triggerOpen()
    await flushPromises()

    const snippetBtn = wrapper.findAll('button').find((b) => b.text().includes('片段库'))
    await snippetBtn?.trigger('click')
    await flushPromises()

    await wrapper.get('[data-testid="snippet-insert-team-1"]').trigger('click')
    const sent = ws1.send.mock.calls.map((c) => JSON.parse(c[0])).filter((f) => f.type === 'input')
    expect(sent.length).toBe(1)
    expect(sent[0].data).toBe('uptime && w')
    expect(sent[0].data.endsWith('\r')).toBe(false)
    wrapper.unmount()
  })

  it('caps auto-reconnect attempts at MAX_RECONNECT_ATTEMPTS instead of looping forever', async () => {
    const openWsSpy = vi.spyOn(api, 'openWs').mockImplementation(async () => new FakeWs() as unknown as WebSocket)
    const wrapper = mount(SshView)
    await flushPromises()

    await wrapper.find('button[aria-label="连接到 dev-app-10"]').trigger('click')
    await flushPromises()
    expect(openWsSpy).toHaveBeenCalledTimes(1)

    // Trigger abnormal close 6 times; only 4 retries should be scheduled (total 5 calls).
    for (let i = 0; i < 6; i += 1) {
      FakeWs.lastInstance?.onclose?.({ code: 1006 } as unknown as CloseEvent)
      await flushPromises()
      vi.advanceTimersByTime(20_000)
      await flushPromises()
    }
    expect(openWsSpy).toHaveBeenCalledTimes(5)
    wrapper.unmount()
  })

  it('blocks auto-reconnect on 4409, renders prod_gate_denied cleanly without raw JSON, and hides auth_ok JSON', async () => {
    const ws1 = new FakeWs()
    const openWsSpy = vi.spyOn(api, 'openWs').mockResolvedValueOnce(ws1 as unknown as WebSocket)
    const wrapper = mount(SshView)
    await flushPromises()

    await wrapper.find('button[aria-label="连接到 dev-app-10"]').trigger('click')
    await flushPromises()
    ws1.triggerOpen()
    await flushPromises()

    ws1.onmessage?.({
      data: JSON.stringify({ type: 'ws_control', event: 'auth_ok' }),
    } as unknown as MessageEvent)
    await flushPromises()
    expect(wrapper.text()).toContain('双人复核握手验证通过')
    expect(h.writes.join('')).not.toContain('"event":"auth_ok"')

    ws1.onmessage?.({
      data: JSON.stringify({
        type: 'ws_control',
        event: 'prod_gate_denied',
        code: 'CHANGE_TICKET_REQUIRED',
        message: '生产节点连接必须关联已审批变更单',
      }),
    } as unknown as MessageEvent)
    ws1.onclose?.({ code: 4409 } as unknown as CloseEvent)
    await flushPromises()

    const termOutput = h.writes.join('')
    expect(termOutput).not.toContain('"type":"ws_control"')
    expect(termOutput).toContain('生产节点连接必须关联已审批变更单')
    expect(h.notify).toHaveBeenCalledWith(expect.stringContaining('生产节点连接必须关联已审批变更单'), 'error')
    expect(wrapper.text()).toContain('CHANGE_TICKET_REQUIRED')

    vi.advanceTimersByTime(30_000)
    await flushPromises()
    expect(openWsSpy).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })

  it('passes per-tab changeTicket to api.openWs when connecting', async () => {
    const ws1 = new FakeWs()
    const openWsSpy = vi.spyOn(api, 'openWs').mockResolvedValueOnce(ws1 as unknown as WebSocket)
    const wrapper = mount(SshView)
    await flushPromises()

    const crInput = wrapper.get('[data-testid="ssh-change-ticket-input"]')
    await crInput.setValue('CR-2026-0777')
    await wrapper.find('button[aria-label="连接到 dev-app-10"]').trigger('click')
    await flushPromises()

    expect(openWsSpy).toHaveBeenCalledWith('/ws/ssh/10', expect.objectContaining({ changeTicket: 'CR-2026-0777' }))
    wrapper.unmount()
  })
})
