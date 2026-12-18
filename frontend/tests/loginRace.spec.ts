// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { api, getAccessToken, setAccessToken, setAuthExpiredHandler } from '@/api/client'
import { useAuthStore } from '@/stores/auth'

const user = { id: 1, username: 'admin', full_name: 'Admin', role: 'admin', is_active: true }

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

afterEach(() => {
  vi.unstubAllGlobals()
  setAuthExpiredHandler(null)
  setAccessToken('')
})

describe('login overlapping an older session refresh', () => {
  it('does not let an old failed refresh erase a newer successful login', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const refreshStarted = deferred<void>()
    const oldRefresh = deferred<Response>()
    const expired = vi.fn(() => auth.clearSession())
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.endsWith('/dashboard/overview')) return new Response('{}', { status: 401 })
        if (url.endsWith('/auth/refresh')) {
          refreshStarted.resolve()
          return oldRefresh.promise
        }
        if (url.endsWith('/auth/login')) {
          return new Response(JSON.stringify({ access_token: 'new-token', user }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        throw new Error(`Unexpected request: ${url}`)
      }),
    )

    setAccessToken('old-token')
    const oldRequest = api.get('/dashboard/overview').catch((error: Error) => error)
    await refreshStarted.promise
    await auth.login('admin', 'new-password')
    expect(getAccessToken()).toBe('new-token')
    expect(auth.user?.username).toBe('admin')

    oldRefresh.resolve(new Response('{}', { status: 401 }))
    await oldRequest
    expect(getAccessToken()).toBe('new-token')
    expect(auth.user?.username).toBe('admin')
    expect(expired).not.toHaveBeenCalled()
  })

  it('ignores a protected request that returns 401 after a newer login', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const oldResponse = deferred<Response>()
    const expired = vi.fn(() => auth.clearSession())
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/dashboard/overview')) return oldResponse.promise
      if (url.endsWith('/auth/login')) {
        return new Response(JSON.stringify({ access_token: 'new-token', user }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      throw new Error(`Unexpected request: ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)

    setAccessToken('old-token')
    const oldRequest = api.get('/dashboard/overview').catch((error: Error) => error)
    await auth.login('admin', 'new-password')
    oldResponse.resolve(new Response('{}', { status: 401 }))
    await oldRequest
    expect(getAccessToken()).toBe('new-token')
    expect(auth.user?.username).toBe('admin')
    expect(expired).not.toHaveBeenCalled()
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/auth/refresh'))).toBe(false)
  })

  it('ignores an old successful refresh that finishes after a newer login', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const oldRefresh = deferred<Response>()
    const started = deferred<void>()
    const expired = vi.fn()
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.endsWith('/dashboard/overview')) return new Response('{}', { status: 401 })
        if (url.endsWith('/auth/refresh')) {
          started.resolve()
          return oldRefresh.promise
        }
        if (url.endsWith('/auth/login')) {
          return new Response(JSON.stringify({ access_token: 'new-token', user }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        throw new Error(`Unexpected request: ${url}`)
      }),
    )

    setAccessToken('old-token')
    const oldRequest = api.get('/dashboard/overview').catch((error: Error) => error)
    await started.promise
    await auth.login('admin', 'new-password')
    oldRefresh.resolve(
      new Response(JSON.stringify({ access_token: 'stale-token', user }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    await oldRequest
    expect(getAccessToken()).toBe('new-token')
    expect(auth.user?.username).toBe('admin')
    expect(expired).not.toHaveBeenCalled()
  })

  it('refreshes and retries a 401 belonging to the current session', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const expired = vi.fn()
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    let overviewCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        if (url.endsWith('/dashboard/overview')) {
          overviewCalls += 1
          if (overviewCalls === 1) return new Response('{}', { status: 401 })
          expect((init.headers as Record<string, string>).Authorization).toBe('Bearer refreshed-token')
          return new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.endsWith('/auth/refresh')) {
          return new Response(JSON.stringify({ access_token: 'refreshed-token', user }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        throw new Error(`Unexpected request: ${url}`)
      }),
    )

    setAccessToken('old-token')
    expect(await api.get('/dashboard/overview')).toEqual({ ok: true })
    expect(overviewCalls).toBe(2)
    expect(getAccessToken()).toBe('refreshed-token')
    expect(auth.user?.username).toBe('admin')
    expect(expired).not.toHaveBeenCalled()
  })

  it('shares one refresh across concurrent 401s and retries both with its new token', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const expired = vi.fn()
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    let refreshCalls = 0
    const refreshStarted = deferred<void>()
    const refreshReply = deferred<Response>()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        if (url.endsWith('/auth/refresh')) {
          refreshCalls += 1
          refreshStarted.resolve()
          return refreshReply.promise
        }
        if (url.endsWith('/dashboard/overview') || url.endsWith('/alerts/channels')) {
          const token = (init.headers as Record<string, string>).Authorization
          if (token === 'Bearer old-token') return new Response('{}', { status: 401 })
          expect(token).toBe('Bearer refreshed-token')
          return new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        throw new Error(`Unexpected request: ${url}`)
      }),
    )
    setAccessToken('old-token')
    const requests = Promise.all([api.get('/dashboard/overview'), api.get('/alerts/channels')])
    await refreshStarted.promise
    refreshReply.resolve(
      new Response(JSON.stringify({ access_token: 'refreshed-token', user }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    )
    expect(await requests).toEqual([{ ok: true }, { ok: true }])
    expect(refreshCalls).toBe(1)
    expect(auth.user?.username).toBe('admin')
    expect(expired).not.toHaveBeenCalled()
  })

  it('clears a genuinely expired current session', async () => {
    setActivePinia(createPinia())
    const auth = useAuthStore()
    const expired = vi.fn(() => auth.clearSession())
    setAuthExpiredHandler(expired)
    vi.stubGlobal('navigator', { locks: { request: async (_name: string, task: () => Promise<unknown>) => task() } })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.endsWith('/auth/login')) {
          return new Response(JSON.stringify({ access_token: 'current-token', user }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          })
        }
        if (url.endsWith('/dashboard/overview') || url.endsWith('/auth/refresh'))
          return new Response('{}', { status: 401 })
        throw new Error(`Unexpected request: ${url}`)
      }),
    )

    await auth.login('admin', 'password')
    await expect(api.get('/dashboard/overview')).rejects.toThrow('登录状态已失效')
    expect(expired).toHaveBeenCalledOnce()
    expect(getAccessToken()).toBe('')
    expect(auth.user).toBeNull()
  })
})
