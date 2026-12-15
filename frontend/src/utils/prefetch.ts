/**
 * Idle-time prefetch for the authenticated shell.
 *
 * Visitors who sit on the login page do not need the dashboard bundles yet, but
 * the page is otherwise idle: warming `AppLayout.vue` + `DashboardView.vue`
 * (and, through Vite's `__vitePreload`, their static chart chunk) removes the
 * download wait from the post-login redirect. Everything here is best-effort:
 * failures are swallowed so a flaky network can never surface an error on the
 * login screen.
 */
export type PrefetchLoader = () => Promise<unknown> | unknown
export type PrefetchScheduler = (task: () => void) => void

export interface PrefetchPlan {
  /** Decide at call time (after mount) whether the visitor is on the login page. */
  shouldPrefetch: () => boolean
  loaders: ReadonlyArray<PrefetchLoader>
  schedule?: PrefetchScheduler
  isSaveDataEnabled?: () => boolean
}

export const PREFETCH_IDLE_TIMEOUT_MS = 2000
export const PREFETCH_FALLBACK_DELAY_MS = 200

type IdleCapableScope = typeof globalThis & {
  requestIdleCallback?: (callback: () => void, options?: { timeout?: number }) => number
}

/** Run the task when the browser is idle, with a hard deadline as a backstop. */
export function scheduleIdleTask(task: () => void): void {
  const scope = globalThis as IdleCapableScope
  if (typeof scope.requestIdleCallback === 'function') {
    scope.requestIdleCallback(() => task(), { timeout: PREFETCH_IDLE_TIMEOUT_MS })
    return
  }
  setTimeout(task, PREFETCH_FALLBACK_DELAY_MS)
}

type NavigatorWithConnection = Navigator & { connection?: { saveData?: boolean } }

/** Respect data-saver mode: prefetching large bundles would be user-hostile. */
export function isSaveDataEnabled(): boolean {
  if (typeof navigator === 'undefined') return false
  const connection = (navigator as NavigatorWithConnection).connection
  return connection?.saveData === true
}

let prefetchScheduled = false

function runLoaders(loaders: ReadonlyArray<PrefetchLoader>): void {
  for (const load of loaders) {
    try {
      // Swallow both synchronous import errors and rejected import() promises,
      // and keep going so one broken chunk cannot block the others.
      void Promise.resolve(load()).catch(() => undefined)
    } catch {
      // Best-effort only: never surface a prefetch failure to the user.
    }
  }
}

/**
 * Schedule the first eligible prefetch at most once per page load.
 *
 * The check runs synchronously (so it never delays first paint by itself) and
 * the loaders only start from the idle callback.
 */
export function prefetchBundles(plan: PrefetchPlan): void {
  if (prefetchScheduled) return
  if ((plan.isSaveDataEnabled ?? isSaveDataEnabled)()) return
  if (!plan.shouldPrefetch()) return

  prefetchScheduled = true
  const schedule = plan.schedule ?? scheduleIdleTask
  schedule(() => runLoaders(plan.loaders))
}
