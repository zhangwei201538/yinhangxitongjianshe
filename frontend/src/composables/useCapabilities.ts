import { storeToRefs } from 'pinia'
import { useCapabilitiesStore } from '@/stores/capabilities'

/**
 * Loads platform capabilities once per session (cached in Pinia) and exposes explicit 3-state flags.
 */
export function useCapabilities() {
  const store = useCapabilitiesStore()
  const {
    capabilities,
    status,
    error,
    loading,
    loaded,
    isCapabilitiesError,
    isSimulationRegistry,
    isPipelineLiveEnabled,
  } = storeToRefs(store)
  void store.loadOnce()
  return {
    capabilities,
    status,
    error,
    loading,
    loaded,
    isCapabilitiesError,
    isSimulationRegistry,
    isPipelineLiveEnabled,
    refreshCapabilities: () => store.loadOnce(true),
  }
}
