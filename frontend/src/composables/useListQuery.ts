import { onBeforeUnmount, ref, watch } from 'vue'

export interface UseListQueryOptions {
  initialSortBy: string
  initialSortOrder?: 'asc' | 'desc'
  defaultNewSortOrder?: 'asc' | 'desc'
  initialPageSize?: number
  debounceMs?: number
  keyword?: () => string
  onLoad: () => void | Promise<void>
  watchSources?: () => unknown[]
}

/**
 * Shared paged + sorted + debounced keyword list query controller.
 * Keeps page/pageSize/sort/filter watchers deduplicated so resetting to page 1 never fires twice.
 */
export function useListQuery(options: UseListQueryOptions) {
  const page = ref(1)
  const pageSize = ref(options.initialPageSize ?? 20)
  const sortBy = ref(options.initialSortBy)
  const sortOrder = ref<'asc' | 'desc'>(options.initialSortOrder ?? 'desc')
  const keywordDebounced = ref('')
  const defaultNewOrder = options.defaultNewSortOrder ?? 'desc'

  let keywordTimer: ReturnType<typeof setTimeout> | undefined
  let keywordWatcherSuppressed = false

  function resetAndLoad(): void {
    if (page.value !== 1) {
      page.value = 1
      return
    }
    void options.onLoad()
  }

  function syncKeywordNow(): void {
    if (keywordTimer) {
      clearTimeout(keywordTimer)
      keywordTimer = undefined
    }
    const latest = options.keyword ? options.keyword() : ''
    if (keywordDebounced.value !== latest) {
      keywordWatcherSuppressed = true
      keywordDebounced.value = latest
    }
  }

  function flushKeywordAndLoad(): void {
    syncKeywordNow()
    resetAndLoad()
  }

  function toggleSort(field: string): void {
    if (sortBy.value === field) {
      sortOrder.value = sortOrder.value === 'asc' ? 'desc' : 'asc'
    } else {
      sortBy.value = field
      sortOrder.value = defaultNewOrder
    }
    if (page.value !== 1) {
      page.value = 1
      return
    }
    void options.onLoad()
  }

  function sortIndicator(field: string): string {
    if (sortBy.value !== field) return ''
    return sortOrder.value === 'asc' ? '▲' : '▼'
  }

  function buildBaseParams(includePaging = true): URLSearchParams {
    const params = new URLSearchParams()
    if (includePaging) {
      params.set('page', String(page.value))
      params.set('page_size', String(pageSize.value))
      params.set('sort_by', sortBy.value)
      params.set('sort_order', sortOrder.value)
    }
    return params
  }

  watch(pageSize, () => {
    if (page.value !== 1) page.value = 1
    else void options.onLoad()
  })

  watch(page, () => {
    void options.onLoad()
  })

  if (options.keyword) {
    const getKeyword = options.keyword
    const delay = options.debounceMs ?? 300
    watch(getKeyword, () => {
      if (keywordTimer) clearTimeout(keywordTimer)
      keywordTimer = setTimeout(() => {
        keywordTimer = undefined
        keywordDebounced.value = getKeyword()
      }, delay)
    })
  }

  if (options.watchSources || options.keyword) {
    watch(
      () => [...(options.watchSources ? options.watchSources() : []), keywordDebounced.value],
      () => {
        if (keywordWatcherSuppressed) {
          keywordWatcherSuppressed = false
          return
        }
        resetAndLoad()
      },
    )
  }

  onBeforeUnmount(() => {
    if (keywordTimer) clearTimeout(keywordTimer)
  })

  return {
    page,
    pageSize,
    sortBy,
    sortOrder,
    keywordDebounced,
    resetAndLoad,
    syncKeywordNow,
    flushKeywordAndLoad,
    toggleSort,
    sortIndicator,
    buildBaseParams,
  }
}
