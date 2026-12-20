import { computed, ref, type Ref } from 'vue'
import { fetchObsTrace, type ObsTraceDetail } from '@/api/obsCollab'
import { obsErrorMessage, type ObsTabId } from '@/utils/obsFormat'

interface ObsLogsTraceDeps {
  activeTab: Ref<ObsTabId>
  busy: Ref<string>
  logFilters: { service: string; level: string; keyword: string; trace_id: string }
  notify: (text: string, tone?: 'ok' | 'bad') => void
  loadLogs: () => Promise<void>
  loadTraces: () => Promise<void>
}

export function useObsLogsTrace(deps: ObsLogsTraceDeps) {
  const traceDetail = ref<ObsTraceDetail | null>(null)
  const traceModal = ref(false)
  const traceError = ref('')

  async function openTrace(traceId: string): Promise<void> {
    if (!traceId) return
    traceError.value = ''
    deps.busy.value = `trace-${traceId}`
    try {
      traceDetail.value = await fetchObsTrace(traceId)
      traceModal.value = true
    } catch (err) {
      traceError.value = obsErrorMessage(err)
      deps.notify(traceError.value, 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  async function filterByTrace(traceId: string): Promise<void> {
    deps.logFilters.trace_id = traceId
    deps.activeTab.value = 'logs'
    try {
      await deps.loadLogs()
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
    await openTrace(traceId)
  }

  async function applyLogFilters(): Promise<void> {
    deps.busy.value = 'logs'
    try {
      await deps.loadLogs()
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  function resetLogFilters(): void {
    deps.logFilters.service = 'all'
    deps.logFilters.level = 'all'
    deps.logFilters.keyword = ''
    deps.logFilters.trace_id = ''
    void applyLogFilters()
  }

  async function applyTraceFilters(): Promise<void> {
    deps.busy.value = 'traces'
    try {
      await deps.loadTraces()
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    } finally {
      deps.busy.value = ''
    }
  }

  const traceBounds = computed(() => {
    const spans = traceDetail.value?.spans || []
    if (!spans.length) return { min: 0, total: 1 }
    const starts = spans.map((s) => new Date(s.started_at || 0).getTime())
    const min = Math.min(...starts)
    const max = Math.max(...starts.map((t, i) => t + spans[i].duration_ms))
    return { min, total: Math.max(1, max - min) }
  })

  function barStyle(span: { started_at: string | null; duration_ms: number }) {
    const start = new Date(span.started_at || 0).getTime()
    const left = Math.max(0, ((start - traceBounds.value.min) / traceBounds.value.total) * 100)
    const width = Math.max(1.2, (span.duration_ms / traceBounds.value.total) * 100)
    return { left: `${left}%`, width: `${Math.min(100 - left, width)}%` }
  }

  return {
    traceDetail,
    traceModal,
    traceError,
    openTrace,
    filterByTrace,
    applyLogFilters,
    resetLogFilters,
    applyTraceFilters,
    barStyle,
  }
}
