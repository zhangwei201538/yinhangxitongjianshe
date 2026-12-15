import { ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import { useLatestRequest } from '@/composables/usePolling'
import type { DashboardData } from '@/api/types'

export const useSystemStore = defineStore('system', () => {
  const overview = ref<DashboardData | null>(null)
  const loading = ref(false)
  const lastError = ref('')

  let inflight: Promise<void> | null = null
  const latest = useLatestRequest()

  async function loadOverview(force = false): Promise<void> {
    if (inflight && !force) return inflight
    const token = latest.begin()
    loading.value = true
    const task = (async () => {
      try {
        const data = await api.get<DashboardData>('/dashboard/overview')
        if (latest.isCurrent(token)) {
          overview.value = data
          lastError.value = ''
        }
      } catch (error) {
        if (latest.isCurrent(token)) lastError.value = (error as Error).message
      } finally {
        if (latest.isCurrent(token)) {
          loading.value = false
          inflight = null
        }
      }
    })()
    inflight = task
    return task
  }

  /** Wipe cached overview on logout / account switch. */
  function reset(): void {
    latest.begin() // invalidate any in-flight response from the previous session
    inflight = null
    overview.value = null
    loading.value = false
    lastError.value = ''
  }

  return { overview, loading, lastError, loadOverview, reset }
})
