import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { getCapabilities, type SystemCapabilities } from '@/api/bankPlatform'

const FALLBACK_CAPABILITIES: SystemCapabilities = {
  registry_mode: 'simulation',
  pipeline_live_enabled: false,
}

export const useCapabilitiesStore = defineStore('capabilities', () => {
  const capabilities = ref<SystemCapabilities>({ ...FALLBACK_CAPABILITIES })
  const loaded = ref(false)
  let inflight: Promise<SystemCapabilities> | null = null

  const isSimulationRegistry = computed(() => capabilities.value.registry_mode === 'simulation')
  const isPipelineLiveEnabled = computed(() => Boolean(capabilities.value.pipeline_live_enabled))

  async function loadOnce(force = false): Promise<SystemCapabilities> {
    if (loaded.value && !force) return capabilities.value
    if (inflight && !force) return inflight

    inflight = getCapabilities()
      .then((res) => {
        if (res && typeof res === 'object') {
          capabilities.value = {
            ...FALLBACK_CAPABILITIES,
            ...res,
            pipeline_live_enabled: Boolean(res.pipeline_live_enabled),
          }
        }
        loaded.value = true
        return capabilities.value
      })
      .catch(() => {
        // Backend endpoint may not be ready yet; fall back safely to simulation defaults.
        capabilities.value = { ...FALLBACK_CAPABILITIES }
        loaded.value = true
        return capabilities.value
      })
      .finally(() => {
        inflight = null
      })

    return inflight
  }

  function setCapabilities(next: Partial<SystemCapabilities>): void {
    capabilities.value = {
      ...capabilities.value,
      ...next,
    }
    loaded.value = true
  }

  function reset(): void {
    capabilities.value = { ...FALLBACK_CAPABILITIES }
    loaded.value = false
    inflight = null
  }

  return {
    capabilities,
    loaded,
    isSimulationRegistry,
    isPipelineLiveEnabled,
    loadOnce,
    setCapabilities,
    reset,
  }
})
