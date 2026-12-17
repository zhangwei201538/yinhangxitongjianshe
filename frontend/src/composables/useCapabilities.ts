import { storeToRefs } from 'pinia'
import { useCapabilitiesStore } from '@/stores/capabilities'

/**
 * Loads platform capabilities once per session (cached in Pinia) and exposes reactive flags.
 */
export function useCapabilities() {
  const store = useCapabilitiesStore()
  const { capabilities, loaded, isSimulationRegistry, isPipelineLiveEnabled } = storeToRefs(store)
  void store.loadOnce()
  return {
    capabilities,
    loaded,
    isSimulationRegistry,
    isPipelineLiveEnabled,
    refreshCapabilities: () => store.loadOnce(true),
  }
}
