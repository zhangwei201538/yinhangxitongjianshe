import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '@/api/client'
import { loadLocalInboxReadIds, markInboxItemRead } from '@/api/itsm'
import BankOpsShell from '@/components/BankOpsShell.vue'
import MyInboxDrawer from '@/components/MyInboxDrawer.vue'
import { useAuthStore } from '@/stores/auth'

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/', component: { template: '<div />' } }],
  })
}

function createMemoryStorage(): Storage {
  const store = new Map<string, string>()
  return {
    get length() {
      return store.size
    },
    clear() {
      store.clear()
    },
    getItem(key: string) {
      return store.get(key) ?? null
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null
    },
    removeItem(key: string) {
      store.delete(key)
    },
    setItem(key: string, value: string) {
      store.set(key, String(value))
    },
  }
}

describe('A-24 frontend core fixes', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    const memStorage = createMemoryStorage()
    vi.stubGlobal('localStorage', memStorage)
    Object.defineProperty(window, 'localStorage', { value: memStorage, configurable: true, writable: true })
    vi.restoreAllMocks()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('captures X-Correlation-ID header onto ApiError', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: '禁止访问' }), {
        status: 403,
        headers: {
          'Content-Type': 'application/json',
          'X-Correlation-ID': 'corr-2026-abc',
        },
      }),
    )

    await expect(api.get('/itsm/changes')).rejects.toMatchObject({
      name: 'ApiError',
      status: 403,
      message: '禁止访问',
      correlationId: 'corr-2026-abc',
    })
  })

  it('streams downloads via one-time ticket without calling response.blob()', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ ticket: 'dl-once-xyz' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    const clicked: string[] = []
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      clicked.push(this.getAttribute('href') || '')
    })

    await api.download('/packages/42/download', 'app.tar.gz')

    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const ticketBody = JSON.parse(String(fetchSpy.mock.calls[0]?.[1]?.body ?? '{}'))
    expect(ticketBody.path).toBe('/api/v1/packages/42/download')
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(clicked[0]).toBe('/api/v1/packages/42/download?ticket=dl-once-xyz')
  })

  it('sends the /api/v1 path without query to download-ticket and keeps the query on the download URL', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ ticket: 'dl-q-1' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    const clicked: string[] = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(this.getAttribute('href') || '')
    })

    await api.download('/ssh/7/sftp/download?path=%2Ftmp%2Fa.txt', 'a.txt')

    expect(fetchSpy).toHaveBeenCalledTimes(1)
    const ticketBody = JSON.parse(String(fetchSpy.mock.calls[0]?.[1]?.body ?? '{}'))
    expect(ticketBody.path).toBe('/api/v1/ssh/7/sftp/download')
    expect(clicked[0]).toBe('/api/v1/ssh/7/sftp/download?path=%2Ftmp%2Fa.txt&ticket=dl-q-1')
  })

  it('falls back to blob download when download-ticket endpoint returns 404', async () => {
    const createObjectUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:fallback')
    const revokeObjectUrl = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: 'Not Found' }), {
          status: 404,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response('file-bytes', {
          status: 200,
          headers: { 'Content-Type': 'application/octet-stream' },
        }),
      )

    await api.download('/audit/export', 'audit.csv')

    expect(createObjectUrl).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(revokeObjectUrl).toHaveBeenCalledWith('blob:fallback')
  })

  it('persists inbox read state per user in localStorage when backend read endpoint returns 404', async () => {
    vi.spyOn(api, 'post').mockRejectedValueOnce(new ApiError('Not Found', 404))

    const res = await markInboxItemRead('inc-101', 'alice')
    expect(res.persisted).toBe('local')
    expect(loadLocalInboxReadIds('alice').has('inc-101')).toBe(true)
    expect(loadLocalInboxReadIds('bob').has('inc-101')).toBe(false)
  })

  it('keeps inbox read status across reloads in MyInboxDrawer', async () => {
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'alice',
      full_name: 'Alice',
      role: 'operator',
      email: 'alice@bank.local',
      is_active: true,
      last_login_at: null,
    }

    vi.spyOn(api, 'get').mockResolvedValue({
      items: [
        {
          id: 'inc-9',
          type: 'alert',
          source: 'obs',
          title: '核心支付 P1 告警',
          description: '超时率升高',
          priority: 'P1',
          link: '/obs?tab=alerts',
          created_at: '2026-12-20T00:00:00Z',
        },
      ],
    })
    vi.spyOn(api, 'post').mockRejectedValue(new ApiError('Not Found', 404))

    const wrapper = mount(MyInboxDrawer, {
      props: { open: true },
      global: { plugins: [pinia] },
    })
    await flushPromises()

    expect(wrapper.find('[data-testid="inbox-read-inc-9"]').exists()).toBe(true)
    await wrapper.get('[data-testid="inbox-read-inc-9"]').trigger('click')
    await flushPromises()
    expect(wrapper.emitted('unread-change')?.at(-1)).toEqual([0])

    // Re-mount simulates refresh: local persistence must retain read state.
    const wrapper2 = mount(MyInboxDrawer, {
      props: { open: true },
      global: { plugins: [pinia] },
    })
    await flushPromises()
    expect(wrapper2.find('[data-testid="inbox-read-inc-9"]').exists()).toBe(false)
    expect(wrapper2.emitted('unread-change')?.at(-1)).toEqual([0])
  })

  it('polls inbox unread-count and shows P1 unclaimed indicator in BankOpsShell', async () => {
    vi.useFakeTimers()
    const pinia = createPinia()
    setActivePinia(pinia)
    const auth = useAuthStore()
    auth.user = {
      id: 1,
      username: 'ops1',
      full_name: '值班员',
      role: 'operator',
      email: 'ops1@bank.local',
      is_active: true,
      last_login_at: null,
    }
    const getSpy = vi.spyOn(api, 'get').mockResolvedValue({
      unread_count: 5,
      p1_unclaimed_count: 2,
    })

    const wrapper = mount(BankOpsShell, {
      props: {
        systemCode: 'INFRA-OPS',
        systemName: '基础设施',
        systemEn: 'INFRA',
        systemTag: '受控域',
        tabs: [{ id: 'ssh', label: 'SSH' }],
        activeTab: 'ssh',
        sidebarLabel: '主机',
        sidebarItems: [],
      },
      global: { plugins: [pinia, makeRouter()] },
    })
    await flushPromises()

    expect(getSpy).toHaveBeenCalledWith('/itsm/inbox/unread-count', { timeoutMs: 5000 })
    expect(wrapper.get('[data-testid="my-inbox-badge"]').text()).toBe('5')
    expect(wrapper.get('[data-testid="my-inbox-p1-alert"]').text()).toContain('P1×2')
    wrapper.unmount()
  })

  it('formats object detail {code, message} and {message} into readable ApiError message (C7)', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: { code: 'CHANGE_TICKET_REQUIRED', message: '生产操作必须关联变更单' } }),
          { status: 409, headers: { 'Content-Type': 'application/json' } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: { message: '仅允许审批通过的变更单' } }), {
          status: 409,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: [{ loc: ['body', 'command'], msg: '不能为空' }] }), {
          status: 422,
          headers: { 'Content-Type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: { msg: '字段非法' } }), {
          status: 400,
          headers: { 'Content-Type': 'application/json' },
        }),
      )

    await expect(api.post('/batch/jobs', {})).rejects.toMatchObject({
      status: 409,
      message: expect.stringContaining('生产操作必须关联变更单'),
    })
    await expect(api.post('/batch/jobs', {})).rejects.toMatchObject({
      status: 409,
      message: '仅允许审批通过的变更单',
    })
    await expect(api.post('/batch/jobs', {})).rejects.toMatchObject({
      status: 422,
      message: 'command: 不能为空',
    })
    await expect(api.post('/batch/jobs', {})).rejects.toMatchObject({
      status: 400,
      message: '字段非法',
    })
  })
})
