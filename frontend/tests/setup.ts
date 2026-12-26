import { afterEach, beforeEach } from 'vitest'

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
      return store.has(key) ? (store.get(key) ?? null) : null
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null
    },
    removeItem(key: string) {
      store.delete(key)
    },
    setItem(key: string, value: string) {
      store.set(String(key), String(value))
    },
  }
}

function ensureLocalStorage(): void {
  if (typeof window === 'undefined') return
  let working = false
  try {
    working = typeof globalThis.localStorage?.clear === 'function'
  } catch {
    // Node 26 throws when localStorage is accessed without --localstorage-file.
  }
  if (!working) {
    const fallback = createMemoryStorage()
    Object.defineProperty(globalThis, 'localStorage', {
      value: fallback,
      configurable: true,
      writable: true,
    })
    Object.defineProperty(window, 'localStorage', {
      value: fallback,
      configurable: true,
      writable: true,
    })
  }
}

ensureLocalStorage()

const unmockedRequests: string[] = []

const guardedFetch: typeof fetch = (input: RequestInfo | URL, init?: RequestInit) => {
  const method = (init?.method || (typeof input === 'object' && 'method' in input ? input.method : 'GET')).toUpperCase()
  const url =
    typeof input === 'string'
      ? input
      : input instanceof URL
        ? input.toString()
        : typeof input === 'object' && 'url' in input
          ? input.url
          : String(input)
  const label = `${method} ${url}`
  unmockedRequests.push(label)
  return Promise.reject(new Error(`[vitest-network-guard] Blocked unmocked network request: ${label}`))
}

Object.defineProperty(globalThis, 'fetch', {
  value: guardedFetch,
  configurable: true,
  writable: true,
})
if (typeof window !== 'undefined') {
  Object.defineProperty(window, 'fetch', {
    value: guardedFetch,
    configurable: true,
    writable: true,
  })
}

beforeEach(() => {
  ensureLocalStorage()
  unmockedRequests.length = 0
})

afterEach(() => {
  if (unmockedRequests.length > 0) {
    const leaked = [...unmockedRequests]
    unmockedRequests.length = 0
    throw new Error(
      `[vitest-network-guard] Test issued ${leaked.length} unmocked network request(s): ${leaked.join(', ')}. Mock the API call explicitly and unmount mounted components in afterEach.`,
    )
  }
})
