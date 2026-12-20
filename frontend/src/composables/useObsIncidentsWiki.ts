import { type ComputedRef, type Ref } from 'vue'
import type { ObsOncallShift, ObsWikiDoc } from '@/api/obsCollab'
import { useObsIncidents } from '@/composables/useObsIncidents'
import { useObsLogsTrace } from '@/composables/useObsLogsTrace'
import { useObsWiki } from '@/composables/useObsWiki'
import type { ObsTabId } from '@/utils/obsFormat'

interface ObsIncWikiDeps {
  activeTab: Ref<ObsTabId>
  busy: Ref<string>
  canWrite: ComputedRef<boolean>
  isAdmin: ComputedRef<boolean>
  currentUserName: ComputedRef<string>
  oncall: Ref<ObsOncallShift[]>
  wikiDocs: Ref<ObsWikiDoc[]>
  selectedWikiId: Ref<number | null>
  selectedWiki: Ref<ObsWikiDoc | null>
  logFilters: { service: string; level: string; keyword: string; trace_id: string }
  notify: (text: string, tone?: 'ok' | 'bad') => void
  selectWiki: (doc: ObsWikiDoc) => void
  loadOverview: () => Promise<void>
  loadIncidents: () => Promise<void>
  loadOncall: () => Promise<void>
  loadWiki: () => Promise<void>
  loadLogs: () => Promise<void>
  loadTraces: () => Promise<void>
}

export function useObsIncidentsWiki(deps: ObsIncWikiDeps) {
  return {
    ...useObsLogsTrace(deps),
    ...useObsIncidents(deps),
    ...useObsWiki(deps),
  }
}
