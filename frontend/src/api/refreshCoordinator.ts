/**
 * Cross-tab single-flight for refresh-token rotation.
 *
 * The refresh token is a single HttpOnly cookie shared by every tab. If two tabs
 * refresh concurrently, the server's atomic single-use rotation lets only one win
 * and the loser is logged out. Web Locks serializes the refresh across same-origin
 * tabs; a best-effort localStorage mutex covers browsers without Web Locks.
 */
const LOCK_NAME = 'aether-ops-refresh'
const LOCK_KEY = 'aether_ops_refresh_lock'
const LOCK_TTL_MS = 15_000
const ACQUIRE_TIMEOUT_MS = 10_000

interface LocksLike {
  request<T>(name: string, callback: () => Promise<T>): Promise<T>
}

function getLocks(): LocksLike | null {
  if (typeof navigator === 'undefined') return null
  const candidate = (navigator as unknown as { locks?: LocksLike }).locks
  return candidate && typeof candidate.request === 'function' ? candidate : null
}

function getStorage(): Storage | null {
  try {
    return typeof localStorage !== 'undefined' ? localStorage : null
  } catch {
    return null
  }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function acquireLocalStorageLock(): Promise<string | null> {
  const storage = getStorage()
  if (!storage) return null
  const owner = `${Date.now()}-${Math.random().toString(36).slice(2)}`
  const deadline = Date.now() + ACQUIRE_TIMEOUT_MS
  while (Date.now() < deadline) {
    const raw = storage.getItem(LOCK_KEY)
    let current: { owner?: string; expires?: number } | null = null
    try {
      current = raw ? (JSON.parse(raw) as { owner?: string; expires?: number }) : null
    } catch {
      current = null
    }
    if (!current || Number(current.expires ?? 0) <= Date.now()) {
      storage.setItem(LOCK_KEY, JSON.stringify({ owner, expires: Date.now() + LOCK_TTL_MS }))
      await sleep(0)
      try {
        const verified = JSON.parse(storage.getItem(LOCK_KEY) ?? '{}') as { owner?: string }
        if (verified.owner === owner) return owner
      } catch {
        // Retry.
      }
    }
    await sleep(50)
  }
  return null
}

function releaseLocalStorageLock(owner: string): void {
  const storage = getStorage()
  if (!storage) return
  try {
    const current = JSON.parse(storage.getItem(LOCK_KEY) ?? '{}') as { owner?: string }
    if (current.owner === owner) storage.removeItem(LOCK_KEY)
  } catch {
    storage.removeItem(LOCK_KEY)
  }
}

async function runWithLocalStorageLock<T>(task: () => Promise<T>): Promise<T> {
  const owner = await acquireLocalStorageLock()
  if (!owner) return task() // Fail open rather than locking the user out.
  try {
    return await task()
  } finally {
    releaseLocalStorageLock(owner)
  }
}

/** Run the refresh exchange while holding the cross-tab lock. */
export async function runExclusiveRefresh<T>(task: () => Promise<T>): Promise<T> {
  const locks = getLocks()
  if (locks) {
    return locks.request(LOCK_NAME, async () => task())
  }
  return runWithLocalStorageLock(task)
}
