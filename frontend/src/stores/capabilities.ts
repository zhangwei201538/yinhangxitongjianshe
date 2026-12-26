import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { getCapabilities, type SystemCapabilities } from '@/api/bankPlatform'
import { ApiError } from '@/api/client'

export type CapabilitiesStatus = 'idle' | 'loading' | 'loaded' | 'error'

function formatCapabilitiesError(err: unknown): string {
  if (err instanceof ApiError) {
    const statusPart = err.status ? ` (HTTP ${err.status})` : ''
    return `${err.message || '能力接口请求失败'}${statusPart}`
  }
  if (err instanceof Error && err.message.trim()) return err.message.trim()
  return '无法获取平台能力配置'
}

export const useCapabilitiesStore = defineStore('capabilities', () => {
  const capabilities = ref<SystemCapabilities | null>(null)
  const status = ref<CapabilitiesStatus>('idle')
  const error = ref<string | null>(null)
  let inflight: Promise<SystemCapabilities | null> | null = null

  const loading = computed(() => status.value === 'loading')
  const loaded = computed(() => status.value === 'loaded')
  const isCapabilitiesError = computed(() => status.value === 'error')
  const isSimulationRegistry = computed(
    () => status.value === 'loaded' && capabilities.value?.registry_mode === 'simulation',
  )
  const isPipelineLiveEnabled = computed(
    () => status.value === 'loaded' && Boolean(capabilities.value?.pipeline_live_enabled),
  )

  async function loadOnce(force = false): Promise<SystemCapabilities | null> {
    if (!force) {
      if (status.value === 'loaded') return capabilities.value
      if (status.value === 'error') return null
      if (inflight) return inflight
    }

    status.value = 'loading'
    error.value = null
    inflight = getCapabilities()
      .then((res) => {
        if (!res || typeof res !== 'object' || typeof res.registry_mode !== 'string' || !res.registry_mode.trim()) {
          capabilities.value = null
          status.value = 'error'
          error.value = '平台能力接口返回结构异常'
          return null
        }
        capabilities.value = {
          ...res,
          registry_mode: res.registry_mode.trim(),
          pipeline_live_enabled: Boolean(res.pipeline_live_enabled),
        }
        status.value = 'loaded'
        error.value = null
        return capabilities.value
      })
      .catch((err: unknown) => {
        capabilities.value = null
        status.value = 'error'
        error.value = formatCapabilitiesError(err)
        return null
      })
      .finally(() => {
        inflight = null
      })

    return inflight
  }

  function setCapabilities(next: Partial<SystemCapabilities>): void {
    const current = capabilities.value ?? { registry_mode: 'harbor', pipeline_live_enabled: false }
    capabilities.value = {
      ...current,
      ...next,
      pipeline_live_enabled:
        next.pipeline_live_enabled !== undefined
          ? Boolean(next.pipeline_live_enabled)
          : Boolean(current.pipeline_live_enabled),
    }
    status.value = 'loaded'
    error.value = null
  }

  function reset(): void {
    capabilities.value = null
    status.value = 'idle'
    error.value = null
    inflight = null
  }

  return {
    capabilities,
    status,
    error,
    loading,
    loaded,
    isCapabilitiesError,
    isSimulationRegistry,
    isPipelineLiveEnabled,
    loadOnce,
    setCapabilities,
    reset,
  }
})
