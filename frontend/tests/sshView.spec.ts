// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import type { VueWrapper } from '@vue/test-utils'
import SshView from '@/views/SshView.vue'

const h = vi.hoisted(() => {
  const assets = [
    {
      id: 7,
      hostname: 'ssh-test-7',
      ip: '10.20.0.7',
      port: 22,
      ssh_user: 'root',
      auth_type: 'password',
      group_name: 'test-group',
      region: '',
      os_info: '',
      cpu_cores: 0,
      memory_gb: 0,
      disk_gb: 0,
      tags: [],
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
        id: 8,
        hostname: 'ssh-test-8',
        ip: '10.20.0.8',
        port: 22,
        ssh_user: 'root',
        auth_type: 'password',
        group_name: 'test-group',
        region: '',
        os_info: '',
        cpu_cores: 0,
        memory_gb: 0,
        disk_gb: 0,
        tags: [],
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
    return { assets, openWs: vi.fn(), confirmDialog: vi.fn(async () => true) }
})

vi.mock('vue-router', () => ({ useRoute: () => ({ query: {} }) }))
vi.mock('@/api/client', () => ({ api: { openWs: h.openWs } }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({ user: { username: 'admin', role: 'admin' }, isOperator: true, isAdmin: true }),
}))
vi.mock('@/stores/cmdb', () => ({
  useCmdbStore: () => ({ allAssets: h.assets, loadAllAssets: vi.fn(async () => {}) }),
}))
vi.mock('@/stores/ui', () => ({
  useUiStore: () => ({ notify: vi.fn(), confirmDialog: h.confirmDialog }),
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
    write(): void {}
    focus(): void {}
    dispose(): void {}
  },
}))
vi.mock('@xterm/addon-fit', () => ({ FitAddon: class { fit(): void {} } }))

class FakeSocket {
  static OPEN = 1
  static CLOSED = 3
  readyState = 1
  onopen: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onclose: ((event: CloseEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  close = vi.fn()
  send = vi.fn()
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

const mounted: VueWrapper[] = []

async function mountView(): Promise<VueWrapper> {
  vi.stubGlobal('WebSocket', FakeSocket)
  vi.stubGlobal('ResizeObserver', class {
    observe(): void {}
    disconnect(): void {}
  })
  const wrapper = mount(SshView)
  mounted.push(wrapper)
  await flushPromises()
  return wrapper
}

function toolbarButton(wrapper: VueWrapper, label: string) {
  const button = wrapper.findAll('button').find((item) => item.text().includes(label))
  if (!button) throw new Error(`未找到按钮: ${label}`)
  return button
}

afterEach(() => {
  while (mounted.length) mounted.pop()?.unmount()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

describe('SshView connection epoch', () => {
  it('establishes the socket without closing a freshly created connection', async () => {
    const socket = new FakeSocket()
    h.openWs.mockResolvedValueOnce(socket)
    const wrapper = await mountView()

    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()

    expect(h.openWs).toHaveBeenCalledWith('/ws/ssh/7')
    expect(socket.close).not.toHaveBeenCalled()
    expect(socket.onopen).toBeTypeOf('function')

    socket.onopen?.(new Event('open'))
    await flushPromises()
    expect(wrapper.text()).toContain('SSH 双向实时通道已建立')
  })

  it('releases a stale socket superseded while its ticket was still in flight', async () => {
    const first = deferred<FakeSocket>()
    const second = deferred<FakeSocket>()
    h.openWs.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const wrapper = await mountView()

    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    await toolbarButton(wrapper, '断开连接').trigger('click')
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    expect(h.openWs).toHaveBeenCalledTimes(2)

    const stale = new FakeSocket()
    first.resolve(stale)
    await flushPromises()
    // 旧连接的守卫必须关闭 socket，且不得再挂回调覆盖新连接的状态。
    expect(stale.close).toHaveBeenCalledTimes(1)
    expect(stale.onopen).toBeNull()
    expect(wrapper.text()).toContain('正在建立 SSH 双向通道...')

    const current = new FakeSocket()
    second.resolve(current)
    await flushPromises()
    expect(current.close).not.toHaveBeenCalled()
    expect(current.onopen).toBeTypeOf('function')

    current.onopen?.(new Event('open'))
    await flushPromises()
    expect(wrapper.text()).toContain('SSH 双向实时通道已建立')
    expect(stale.close).toHaveBeenCalledTimes(1)
  })
})

describe('SshView selection vs connection state', () => {
  it('shows the selected badge before connecting and the connected badge after', async () => {
    const wrapper = await mountView()
    expect(wrapper.text()).toContain('当前选中')
    expect(wrapper.text()).not.toContain('已连接')

    const socket = new FakeSocket()
    h.openWs.mockResolvedValueOnce(socket)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    socket.onopen?.(new Event('open'))
    await flushPromises()

    expect(wrapper.text()).toContain('已连接')
    expect(wrapper.text()).not.toContain('当前选中')
  })

  it('does not change selection when the switch confirmation is cancelled', async () => {
    const wrapper = await mountView()
    const socket = new FakeSocket()
    h.openWs.mockResolvedValueOnce(socket)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    socket.onopen?.(new Event('open'))
    await flushPromises()

    h.confirmDialog.mockResolvedValueOnce(false)
    await wrapper.find('button[aria-label="连接到 ssh-test-8"]').trigger('click')
    await flushPromises()

    // Cancelled switch: still one connection, still asset 7 selected/connected.
    expect(h.openWs).toHaveBeenCalledTimes(1)
    const firstRow = wrapper.findAll('button').find((node) => node.text().includes('ssh-test-7'))
    expect(firstRow?.text()).toContain('已连接')
    const secondRow = wrapper.findAll('button').find((node) => node.text().includes('ssh-test-8'))
    expect(secondRow?.text()).not.toContain('当前选中')
  })

  it('does not expose the interactive top command as a quick command', async () => {
    const wrapper = await mountView()
    const labels = wrapper.findAll('button').map((node) => node.text())
    expect(labels).not.toContain('top')
  })

  it('confirms toolbar reconnect when the selected target differs from the active connection', async () => {
    const wrapper = await mountView()
    const socket = new FakeSocket()
    h.openWs.mockResolvedValueOnce(socket)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    socket.onopen?.(new Event('open'))
    await flushPromises()

    // Selecting another row is not itself a connection switch.
    const secondRow = wrapper.findAll('button').find((node) => node.text().includes('ssh-test-8'))
    await secondRow?.trigger('click')
    await flushPromises()
    expect(h.confirmDialog).not.toHaveBeenCalled()

    // The toolbar button must confirm before tearing down the live session.
    h.confirmDialog.mockResolvedValueOnce(false)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    expect(h.confirmDialog).toHaveBeenCalledTimes(1)
    expect(h.openWs).toHaveBeenCalledTimes(1)
    expect(socket.close).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('SSH 双向实时通道已建立')
  })

  it('accepts the confirmed toolbar switch and reconnects to the new host', async () => {
    const wrapper = await mountView()
    const first = new FakeSocket()
    const second = new FakeSocket()
    h.openWs.mockResolvedValueOnce(first)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    first.onopen?.(new Event('open'))
    await flushPromises()

    const secondRow = wrapper.findAll('button').find((node) => node.text().includes('ssh-test-8'))
    await secondRow?.trigger('click')
    await flushPromises()
    h.openWs.mockResolvedValueOnce(second)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()

    expect(h.confirmDialog).toHaveBeenCalledTimes(1)
    expect(first.close).toHaveBeenCalledTimes(1)
    expect(h.openWs).toHaveBeenLastCalledWith('/ws/ssh/8')
  })

  it('confirms a fast switch while the ticket request is still in flight', async () => {
    const wrapper = await mountView()
    const pending = deferred<FakeSocket>()
    h.openWs.mockReturnValueOnce(pending.promise)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()

    // connecting=true but socket is still null during the ticket request.
    h.confirmDialog.mockResolvedValueOnce(false)
    await wrapper.find('button[aria-label="连接到 ssh-test-8"]').trigger('click')
    await flushPromises()

    expect(h.confirmDialog).toHaveBeenCalledTimes(1)
    expect(h.openWs).toHaveBeenCalledTimes(1)
    expect(wrapper.text()).toContain('正在建立 SSH 双向通道...')
  })

  it('does not offer a switch confirmation when the old socket already closed', async () => {
    const wrapper = await mountView()
    const first = new FakeSocket()
    h.openWs.mockResolvedValueOnce(first)
    await toolbarButton(wrapper, '连接 / 重连').trigger('click')
    await flushPromises()
    first.onopen?.(new Event('open'))
    await flushPromises()

    first.onclose?.({ code: 1000 } as unknown as CloseEvent)
    await flushPromises()

    const second = new FakeSocket()
    h.openWs.mockResolvedValueOnce(second)
    await wrapper.find('button[aria-label="连接到 ssh-test-8"]').trigger('click')
    await flushPromises()

    expect(h.confirmDialog).not.toHaveBeenCalled()
    expect(h.openWs).toHaveBeenCalledTimes(2)
    expect(h.openWs).toHaveBeenLastCalledWith('/ws/ssh/8')
  })
})
