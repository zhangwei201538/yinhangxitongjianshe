import { ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '@/api/client'
import { useLatestRequest } from '@/composables/usePolling'
import type { Asset, CmdbMeta } from '@/api/types'

export const useCmdbStore = defineStore('cmdb', () => {
  const allAssets = ref<Asset[]>([])
  const meta = ref<CmdbMeta>({ groups: [], regions: [], tags: [] })
  const loadingAssets = ref(false)
  const loadingMeta = ref(false)
  const assetsLoaded = ref(false)
  const metaLoaded = ref(false)

  let assetsInflight: Promise<void> | null = null
  let metaInflight: Promise<void> | null = null
  const assetsLatest = useLatestRequest()
  const metaLatest = useLatestRequest()

  async function loadAllAssets(force = false): Promise<void> {
    if (assetsInflight && !force) return assetsInflight
    if (assetsLoaded.value && !force) return
    const token = assetsLatest.begin()
    loadingAssets.value = true
    const task = (async () => {
      try {
        const rows = await api.get<Asset[]>('/cmdb/assets')
        if (assetsLatest.isCurrent(token)) {
          allAssets.value = rows
          assetsLoaded.value = true
        }
      } catch {
        // Keep the previous snapshot; page-level callers surface their own errors.
      } finally {
        if (assetsLatest.isCurrent(token)) {
          loadingAssets.value = false
          assetsInflight = null
        }
      }
    })()
    assetsInflight = task
    return task
  }

  async function loadMeta(force = false): Promise<void> {
    if (metaInflight && !force) return metaInflight
    if (metaLoaded.value && !force) return
    const token = metaLatest.begin()
    loadingMeta.value = true
    const task = (async () => {
      try {
        const data = await api.get<CmdbMeta>('/cmdb/meta')
        if (metaLatest.isCurrent(token)) {
          meta.value = data
          metaLoaded.value = true
        }
      } catch {
        // Keep the previous metadata snapshot.
      } finally {
        if (metaLatest.isCurrent(token)) {
          loadingMeta.value = false
          metaInflight = null
        }
      }
    })()
    metaInflight = task
    return task
  }

  /** Wipe cached assets/meta on logout / account switch. */
  function reset(): void {
    assetsLatest.begin() // invalidate any in-flight response from the previous session
    metaLatest.begin()
    assetsInflight = null
    metaInflight = null
    allAssets.value = []
    meta.value = { groups: [], regions: [], tags: [] }
    loadingAssets.value = false
    loadingMeta.value = false
    assetsLoaded.value = false
    metaLoaded.value = false
  }

  return { allAssets, meta, loadingAssets, loadingMeta, assetsLoaded, metaLoaded, loadAllAssets, loadMeta, reset }
})
