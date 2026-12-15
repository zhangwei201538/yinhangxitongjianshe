import { afterEach, describe, expect, it } from 'vitest'
import { runExclusiveRefresh } from '@/api/refreshCoordinator'

const originalNavigator = globalThis.navigator

afterEach(() => {
  Object.defineProperty(globalThis, 'navigator', { value: originalNavigator, configurable: true })
  Reflect.deleteProperty(globalThis, 'localStorage')
})

describe('cross-tab refresh single-flight', () => {
  it('serializes refreshes through Web Locks', async () => {
    let queue: Promise<unknown> = Promise.resolve()
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: {
        locks: {
          request: <T>(_name: string, callback: () => Promise<T>) => {
            const next = queue.then(callback)
            queue = next.then(
              () => undefined,
              () => undefined,
            )
            return next
          },
        },
      },
    })

    let active = 0
    let maxActive = 0
    const task = async (label: string) => {
      active += 1
      maxActive = Math.max(maxActive, active)
      await new Promise((resolve) => setTimeout(resolve, 20))
      active -= 1
      return label
    }

    const results = await Promise.all([
      runExclusiveRefresh(() => task('tab-a')),
      runExclusiveRefresh(() => task('tab-b')),
    ])
    expect(results).toEqual(['tab-a', 'tab-b'])
    expect(maxActive).toBe(1)
  })

  it('serializes refreshes through the localStorage fallback when Web Locks is missing', async () => {
    Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {} })
    const values = new Map<string, string>()
    Object.defineProperty(globalThis, 'localStorage', {
      configurable: true,
      value: {
        getItem: (key: string) => values.get(key) ?? null,
        setItem: (key: string, value: string) => values.set(key, value),
        removeItem: (key: string) => values.delete(key),
        clear: () => values.clear(),
      },
    })

    let active = 0
    let maxActive = 0
    const task = async () => {
      active += 1
      maxActive = Math.max(maxActive, active)
      await new Promise((resolve) => setTimeout(resolve, 20))
      active -= 1
    }

    await Promise.all([runExclusiveRefresh(task), runExclusiveRefresh(task)])
    expect(maxActive).toBe(1)
    expect(values.has('aether_ops_refresh_lock')).toBe(false)
  })
})
