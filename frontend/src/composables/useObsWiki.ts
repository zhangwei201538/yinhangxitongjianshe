import { reactive, ref, type ComputedRef, type Ref } from 'vue'
import { createObsWiki, deleteObsWiki, updateObsWiki, type ObsWikiDoc } from '@/api/obsCollab'
import { obsErrorMessage, type ObsTabId } from '@/utils/obsFormat'

interface ObsWikiDeps {
  activeTab: Ref<ObsTabId>
  isAdmin: ComputedRef<boolean>
  wikiDocs: Ref<ObsWikiDoc[]>
  selectedWikiId: Ref<number | null>
  selectedWiki: Ref<ObsWikiDoc | null>
  notify: (text: string, tone?: 'ok' | 'bad') => void
  selectWiki: (doc: ObsWikiDoc) => void
  loadWiki: () => Promise<void>
  loadIncidents: () => Promise<void>
}

export function useObsWiki(deps: ObsWikiDeps) {
  const wikiModal = ref(false)
  const editingWikiId = ref<number | null>(null)
  const wikiError = ref('')
  const wikiForm = reactive({ title: '', category: 'runbook', tagsText: '', summary: '', content_md: '' })

  function openWikiFromIncident(docId: number): void {
    deps.selectedWikiId.value = docId
    deps.selectedWiki.value = deps.wikiDocs.value.find((d) => d.id === docId) || null
    deps.activeTab.value = 'wiki'
    void deps.loadWiki()
  }

  function openWikiModal(doc?: ObsWikiDoc): void {
    wikiError.value = ''
    editingWikiId.value = doc?.id ?? null
    Object.assign(
      wikiForm,
      doc
        ? {
            title: doc.title,
            category: doc.category,
            tagsText: doc.tags.join('，'),
            summary: doc.summary,
            content_md: doc.content_md,
          }
        : { title: '', category: 'runbook', tagsText: '', summary: '', content_md: '' },
    )
    wikiModal.value = true
  }

  async function saveWiki(): Promise<void> {
    wikiError.value = ''
    if (!wikiForm.title.trim()) {
      wikiError.value = '请填写文档标题'
      return
    }
    try {
      const payload = {
        title: wikiForm.title.trim(),
        category: wikiForm.category,
        summary: wikiForm.summary,
        content_md: wikiForm.content_md,
        tags: wikiForm.tagsText
          .split(/[,，\s]+/)
          .map((x) => x.trim())
          .filter(Boolean),
      }
      const saved =
        editingWikiId.value !== null ? await updateObsWiki(editingWikiId.value, payload) : await createObsWiki(payload)
      deps.notify(`Wiki 文档《${saved.title}》已${editingWikiId.value !== null ? '更新' : '创建'}`)
      wikiModal.value = false
      await deps.loadWiki()
      deps.selectWiki(deps.wikiDocs.value.find((d) => d.id === saved.id) || saved)
    } catch (err) {
      wikiError.value = obsErrorMessage(err)
    }
  }

  async function removeWiki(doc: ObsWikiDoc): Promise<void> {
    if (!deps.isAdmin.value || !window.confirm(`确认删除 Wiki 文档《${doc.title}》？`)) return
    try {
      await deleteObsWiki(doc.id)
      if (deps.selectedWikiId.value === doc.id) {
        deps.selectedWikiId.value = null
        deps.selectedWiki.value = null
      }
      deps.notify(`Wiki 文档《${doc.title}》已删除`)
      await Promise.all([deps.loadWiki(), deps.loadIncidents()])
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  async function applyWikiFilters(): Promise<void> {
    try {
      await deps.loadWiki()
    } catch (err) {
      deps.notify(obsErrorMessage(err), 'bad')
    }
  }

  return {
    wikiModal,
    editingWikiId,
    wikiError,
    wikiForm,
    openWikiFromIncident,
    openWikiModal,
    saveWiki,
    removeWiki,
    applyWikiFilters,
  }
}
