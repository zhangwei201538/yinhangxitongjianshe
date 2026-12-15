import { onMounted, onUnmounted } from 'vue'

interface PollingOptions {
  /** Run immediately on mount (default true). */
  immediate?: boolean
  /** Skip the tick when this returns false. */
  enabled?: () => boolean
}

/**
 * Visibility-aware, non-overlapping polling.
 * The next tick is scheduled only after the previous task settles, so a slow request
 * can never stack up. While the document is hidden, no work runs; becoming visible
 * triggers an immediate tick.
 */
export function usePolling(
  task: () => Promise<unknown> | unknown,
  intervalMs: number | (() => number),
  options: PollingOptions = {},
) {
  let timer: number | null = null
  let running = false
  let stopped = false

  const interval = (): number => (typeof intervalMs === 'function' ? intervalMs() : intervalMs)

  function clearTimer(): void {
    if (timer !== null) {
      window.clearTimeout(timer)
      timer = null
    }
  }

  function schedule(): void {
    if (stopped || timer !== null) return
    timer = window.setTimeout(() => void run(), interval())
  }

  async function run(): Promise<void> {
    timer = null
    if (stopped) return
    if (options.enabled && !options.enabled()) {
      schedule()
      return
    }
    if (document.hidden || running) {
      schedule()
      return
    }
    running = true
    try {
      await task()
    } catch (error) {
      // Page loaders surface their own errors; do not kill the polling loop.
      console.error('polling task failed', error)
    } finally {
      running = false
      schedule()
    }
  }

  function onVisibilityChange(): void {
    if (document.hidden) return
    clearTimer()
    void run()
  }

  function start(): void {
    stopped = false
    schedule()
  }

  function stop(): void {
    stopped = true
    clearTimer()
  }

  onMounted(() => {
    document.addEventListener('visibilitychange', onVisibilityChange)
    if (options.immediate === false) schedule()
    else void run()
  })

  onUnmounted(() => {
    document.removeEventListener('visibilitychange', onVisibilityChange)
    stop()
  })

  return { start, stop, runNow: run }
}

/** Guards against out-of-order responses when filters change quickly. */
export function useLatestRequest() {
  let sequence = 0
  return {
    begin(): number {
      sequence += 1
      return sequence
    },
    isCurrent(token: number): boolean {
      return token === sequence
    },
  }
}
