// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type PrefetchModule = typeof import('@/utils/prefetch')

let prefetch: PrefetchModule

async function flushMicrotasks(): Promise<void> {
  await Promise.resolve()
  await Promise.resolve()
}

beforeEach(async () => {
  vi.resetModules()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  prefetch = await import('@/utils/prefetch')
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('login page prefetch', () => {
  it('schedules every loader once when enabled, and never twice', async () => {
    const first = vi.fn(async () => undefined)
    const second = vi.fn(async () => undefined)
    const schedule = vi.fn((task: () => void) => task())

    prefetch.prefetchBundles({
      shouldPrefetch: () => true,
      loaders: [first, second],
      schedule,
      isSaveDataEnabled: () => false,
    })
    await flushMicrotasks()

    expect(first).toHaveBeenCalledTimes(1)
    expect(second).toHaveBeenCalledTimes(1)

    prefetch.prefetchBundles({
      shouldPrefetch: () => true,
      loaders: [first, second],
      schedule,
      isSaveDataEnabled: () => false,
    })
    await flushMicrotasks()

    expect(schedule).toHaveBeenCalledTimes(1)
    expect(first).toHaveBeenCalledTimes(1)
    expect(second).toHaveBeenCalledTimes(1)
  })

  it('does nothing when the user is not on the login page', async () => {
    const loader = vi.fn(async () => undefined)
    const schedule = vi.fn((task: () => void) => task())

    prefetch.prefetchBundles({
      shouldPrefetch: () => false,
      loaders: [loader],
      schedule,
      isSaveDataEnabled: () => false,
    })
    await flushMicrotasks()

    expect(schedule).not.toHaveBeenCalled()
    expect(loader).not.toHaveBeenCalled()
  })

  it('skips prefetching when navigator.connection.saveData is on', async () => {
    vi.stubGlobal('navigator', { connection: { saveData: true } })
    const loader = vi.fn(async () => undefined)
    const schedule = vi.fn((task: () => void) => task())

    prefetch.prefetchBundles({
      shouldPrefetch: () => true,
      loaders: [loader],
      schedule,
    })
    await flushMicrotasks()

    expect(schedule).not.toHaveBeenCalled()
    expect(loader).not.toHaveBeenCalled()
  })

  it('never surfaces loader failures and still runs the other loaders', async () => {
    const throwsSynchronously = () => {
      throw new Error('sync import failure')
    }
    const rejects = () => Promise.reject(new Error('async import failure'))
    const healthy = vi.fn(async () => undefined)
    const schedule = vi.fn((task: () => void) => task())

    expect(() =>
      prefetch.prefetchBundles({
        shouldPrefetch: () => true,
        loaders: [throwsSynchronously, rejects, healthy],
        schedule,
        isSaveDataEnabled: () => false,
      }),
    ).not.toThrow()

    await flushMicrotasks()
    expect(healthy).toHaveBeenCalledTimes(1)
  })

  it('prefers requestIdleCallback with a timeout when the browser supports it', async () => {
    let idleCallback: (() => void) | null = null
    const requestIdleCallback = vi.fn((callback: () => void, _options?: { timeout?: number }) => {
      idleCallback = callback
      return 1
    })
    vi.stubGlobal('requestIdleCallback', requestIdleCallback)

    const loader = vi.fn(async () => undefined)
    prefetch.prefetchBundles({ shouldPrefetch: () => true, loaders: [loader] })

    expect(requestIdleCallback).toHaveBeenCalledTimes(1)
    expect(requestIdleCallback.mock.calls[0]?.[1]).toMatchObject({ timeout: expect.any(Number) })
    expect(loader).not.toHaveBeenCalled()

    idleCallback!()
    await flushMicrotasks()

    expect(loader).toHaveBeenCalledTimes(1)
  })

  it('falls back to setTimeout when requestIdleCallback is unavailable', async () => {
    vi.stubGlobal('requestIdleCallback', undefined)
    vi.useFakeTimers()
    const timeoutSpy = vi.spyOn(globalThis, 'setTimeout')

    const loader = vi.fn(async () => undefined)
    prefetch.prefetchBundles({ shouldPrefetch: () => true, loaders: [loader] })

    expect(timeoutSpy).toHaveBeenCalledTimes(1)
    expect(loader).not.toHaveBeenCalled()

    await vi.runAllTimersAsync()

    expect(loader).toHaveBeenCalledTimes(1)
  })
})
