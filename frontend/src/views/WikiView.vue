<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { BookOpen, Globe, Plus, RefreshCw } from '@lucide/vue'
import PageHeader from '@/components/PageHeader.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
import WikiEditorPane from '@/components/wiki/WikiEditorPane.vue'
import WikiReaderPane from '@/components/wiki/WikiReaderPane.vue'
import WikiTreeSidebar, { type FlattenedWikiNode } from '@/components/wiki/WikiTreeSidebar.vue'
import WikiVersionsModal from '@/components/wiki/WikiVersionsModal.vue'
import {
  createWikiPage,
  deleteWikiPage,
  getWikiPage,
  getWikiVersion,
  listWikiPages,
  listWikiVersions,
  restoreWikiVersion,
  updateWikiPage,
  uploadWikiAttachment,
  uploadWikiPageImage,
  type WikiCategory,
  type WikiPageItem,
  type WikiPageVersionItem,
} from '@/api/bankPlatform'
import { useLatestRequest } from '@/composables/usePolling'
import { useAppContextStore } from '@/stores/appContext'
import { useAuthStore } from '@/stores/auth'
import { useUiStore } from '@/stores/ui'

type EditorMode = 'view' | 'create' | 'edit'

const WIKI_CATEGORIES: Array<{ value: WikiCategory; label: string }> = [
  { value: 'overview', label: '系统概览' },
  { value: 'api', label: '接口契约' },
  { value: 'deploy', label: '部署指南' },
  { value: 'runbook', label: '运维手册 (Runbook)' },
  { value: 'postmortem', label: '故障复盘' },
]

const route = useRoute()
const appContext = useAppContextStore()
const auth = useAuthStore()
const ui = useUiStore()

const wikiTree = ref<WikiPageItem[]>([])
const selectedPage = ref<WikiPageItem | null>(null)
const loadingTree = ref(false)
const loadingPage = ref(false)
const savingPage = ref(false)
const loadError = ref('')

const searchQuery = ref('')
const categoryFilter = ref<'all' | WikiCategory>('all')
const editorMode = ref<EditorMode>('view')
const showLivePreview = ref(true)
const uploadingImage = ref(false)
const editorRef = ref<InstanceType<typeof WikiEditorPane> | null>(null)
const versionsModalOpen = ref(false)
const loadingVersions = ref(false)
const rollingBackVersion = ref(false)
const wikiVersions = ref<WikiPageVersionItem[]>([])
const previewVersion = ref<WikiPageVersionItem | null>(null)

const editForm = reactive({
  title: '',
  category: 'overview' as WikiCategory,
  parent_id: '' as number | '',
  content_md: '',
})

const treeLatest = useLatestRequest()
const pageLatest = useLatestRequest()
const selectedAppId = computed(() => appContext.selectedAppId)

function handleAppSwitch(value: number | ''): void {
  appContext.selectApp(value === '' ? null : Number(value))
}

const canWriteWiki = computed(() => {
  if (auth.isAdmin) return true
  const roles = appContext.selectedApp?.my_roles ?? []
  if (roles.length === 0) return auth.isOperator
  return roles.some((r) => r === 'dev' || r === 'qa' || r === 'ops')
})

function flattenWikiTree(nodes: WikiPageItem[], depth = 0): FlattenedWikiNode[] {
  const result: FlattenedWikiNode[] = []
  for (const node of nodes) {
    result.push({ page: node, depth })
    if (node.children && node.children.length > 0) {
      result.push(...flattenWikiTree(node.children, depth + 1))
    }
  }
  return result
}

const flatTreeNodes = computed(() => flattenWikiTree(wikiTree.value))
const parentCandidatePages = computed(() => {
  const editingId = editorMode.value === 'edit' ? selectedPage.value?.id : null
  return flatTreeNodes.value.filter((item) => item.page.id !== editingId)
})

function categoryLabel(cat: string): string {
  return WIKI_CATEGORIES.find((c) => c.value === cat)?.label ?? cat
}

function categoryTone(cat: string): 'info' | 'success' | 'warning' | 'danger' | 'neutral' {
  if (cat === 'postmortem') return 'danger'
  if (cat === 'runbook') return 'warning'
  if (cat === 'deploy') return 'success'
  if (cat === 'api') return 'info'
  return 'neutral'
}

async function openWikiPage(pageId: number): Promise<void> {
  const token = pageLatest.begin()
  loadingPage.value = true
  try {
    const detail = await getWikiPage(pageId)
    if (!pageLatest.isCurrent(token)) return
    selectedPage.value = detail
    editorMode.value = 'view'
  } catch (err) {
    if (pageLatest.isCurrent(token)) ui.notify((err as Error).message || '加载 Wiki 文档详情失败', 'error')
  } finally {
    if (pageLatest.isCurrent(token)) loadingPage.value = false
  }
}

async function loadWikiTree(preferredPageId?: number | null): Promise<void> {
  const appId = selectedAppId.value
  const token = treeLatest.begin()
  if (!appId) {
    wikiTree.value = []
    selectedPage.value = null
    return
  }

  loadingTree.value = true
  loadError.value = ''
  try {
    const res = await listWikiPages({
      app_id: appId,
      q: searchQuery.value.trim() || undefined,
      category: categoryFilter.value === 'all' ? undefined : categoryFilter.value,
      view: 'tree',
    })
    if (!treeLatest.isCurrent(token)) return
    wikiTree.value = res.items ?? []

    const flat = flattenWikiTree(wikiTree.value)
    if (flat.length === 0) {
      selectedPage.value = null
      return
    }
    const queryPageId = Number(route.query.page_id)
    const desiredId =
      preferredPageId ??
      (Number.isFinite(queryPageId) && queryPageId > 0 ? queryPageId : null) ??
      selectedPage.value?.id ??
      null
    const target = desiredId && flat.some((n) => n.page.id === desiredId) ? desiredId : flat[0].page.id
    await openWikiPage(target)
  } catch (err) {
    if (treeLatest.isCurrent(token)) loadError.value = (err as Error).message || '加载业务 Wiki 目录失败'
  } finally {
    if (treeLatest.isCurrent(token)) loadingTree.value = false
  }
}

function startCreatePage(parentId: number | '' = ''): void {
  editForm.title = ''
  editForm.category = categoryFilter.value === 'all' ? 'overview' : categoryFilter.value
  editForm.parent_id = parentId
  editForm.content_md = '# 文档标题\n\n## 背景与目标\n\n## 操作步骤\n1. '
  editorMode.value = 'create'
}

function startEditPage(): void {
  if (!selectedPage.value) return
  editForm.title = selectedPage.value.title
  const cat = selectedPage.value.category as WikiCategory
  editForm.category = WIKI_CATEGORIES.some((c) => c.value === cat) ? cat : 'overview'
  editForm.parent_id = selectedPage.value.parent_id ?? ''
  editForm.content_md = selectedPage.value.content_md ?? ''
  editorMode.value = 'edit'
}

async function saveWikiPage(): Promise<void> {
  const appId = selectedAppId.value
  if (!appId || savingPage.value) return
  if (!editForm.title.trim()) {
    ui.notify('请输入文档标题', 'warning')
    return
  }
  savingPage.value = true
  try {
    let saved: WikiPageItem
    if (editorMode.value === 'create') {
      saved = await createWikiPage({
        app_id: appId,
        parent_id: editForm.parent_id ? Number(editForm.parent_id) : null,
        title: editForm.title.trim(),
        category: editForm.category,
        content_md: editForm.content_md,
      })
      ui.notify('Wiki 文档已创建', 'success')
    } else if (selectedPage.value) {
      saved = await updateWikiPage(selectedPage.value.id, {
        parent_id: editForm.parent_id ? Number(editForm.parent_id) : null,
        title: editForm.title.trim(),
        category: editForm.category,
        content_md: editForm.content_md,
      })
      ui.notify(`Wiki 文档已保存（版本 v${saved.version}）`, 'success')
    } else {
      return
    }
    editorMode.value = 'view'
    await loadWikiTree(saved.id)
    selectedPage.value = saved
  } catch (err) {
    ui.notify((err as Error).message || '保存 Wiki 文档失败', 'error')
  } finally {
    savingPage.value = false
  }
}

async function handleDeletePage(): Promise<void> {
  const page = selectedPage.value
  if (!page) return
  const ok = await ui.confirmDialog({
    title: '删除 Wiki 文档',
    message: `确认删除「${page.title}」？该操作不可恢复。`,
    confirmText: '确认删除',
    danger: true,
  })
  if (!ok) return
  try {
    await deleteWikiPage(page.id)
    ui.notify('Wiki 文档已删除', 'success')
    selectedPage.value = null
    await loadWikiTree(null)
  } catch (err) {
    ui.notify((err as Error).message || '删除 Wiki 文档失败', 'error')
  }
}

function clearSearchAndReload(): void {
  searchQuery.value = ''
  void loadWikiTree()
}

async function uploadAndInsertImage(file: File): Promise<void> {
  const appId = selectedAppId.value
  if (!appId || uploadingImage.value) return
  uploadingImage.value = true
  try {
    const res =
      selectedPage.value && editorMode.value === 'edit'
        ? await uploadWikiPageImage(selectedPage.value.id, file)
        : await uploadWikiAttachment(appId, file)
    editorRef.value?.insertAtCursor(`\n![${file.name || 'wiki-image'}](${res.url})\n`)
    ui.notify('图片已上传并插入 Markdown 正文', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '图片上传失败', 'error')
  } finally {
    uploadingImage.value = false
  }
}

async function selectVersionPreview(ver: WikiPageVersionItem): Promise<void> {
  previewVersion.value = ver
  if (!selectedPage.value) return
  try {
    const full = await getWikiVersion(selectedPage.value.id, ver.version)
    if (previewVersion.value?.version === ver.version) previewVersion.value = full
  } catch {
    // Keep summary snapshot if detail lookup is unavailable
  }
}

async function openVersionsModal(): Promise<void> {
  if (!selectedPage.value) return
  versionsModalOpen.value = true
  loadingVersions.value = true
  wikiVersions.value = []
  previewVersion.value = null
  try {
    const rows = await listWikiVersions(selectedPage.value.id)
    wikiVersions.value = rows
    if (rows[0]) await selectVersionPreview(rows[0])
  } catch (err) {
    ui.notify((err as Error).message || '加载 Wiki 版本历史失败', 'error')
  } finally {
    loadingVersions.value = false
  }
}

async function handleRollbackVersion(ver: WikiPageVersionItem): Promise<void> {
  if (!selectedPage.value || rollingBackVersion.value) return
  rollingBackVersion.value = true
  try {
    const restored = await restoreWikiVersion(selectedPage.value.id, ver.version)
    selectedPage.value = restored
    versionsModalOpen.value = false
    ui.notify(`已恢复至 v${ver.version}，当前版本 v${restored.version}`, 'success')
    await loadWikiTree(restored.id)
  } catch (err) {
    ui.notify((err as Error).message || '版本恢复失败', 'error')
  } finally {
    rollingBackVersion.value = false
  }
}

watch(
  selectedAppId,
  () => {
    searchQuery.value = ''
    categoryFilter.value = 'all'
    wikiTree.value = []
    selectedPage.value = null
    editorMode.value = 'view'
    versionsModalOpen.value = false
    wikiVersions.value = []
    previewVersion.value = null
    pageLatest.begin()
    void loadWikiTree()
  },
  { immediate: true },
)

watch(categoryFilter, () => {
  if (selectedAppId.value) void loadWikiTree()
})
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="业务 Wiki 知识库"
      description="按业务应用严格隔离的树形 Markdown 文档库，覆盖系统概览、接口契约、部署手册、Runbook 与告警故障复盘沉淀。"
    >
      <template #actions>
        <AppPicker
          v-if="selectedAppId"
          mode="select"
          :model-value="selectedAppId"
          placeholder="切换业务系统"
          select-test-id="wiki-app-switch"
          @update:model-value="handleAppSwitch"
        />
        <button
          v-if="selectedAppId"
          type="button"
          class="btn btn-secondary btn-sm"
          :disabled="loadingTree"
          @click="loadWikiTree()"
        >
          <RefreshCw class="h-3.5 w-3.5" />
          <span>刷新目录</span>
        </button>
        <button
          v-if="selectedAppId && canWriteWiki"
          type="button"
          data-testid="wiki-new-page-btn"
          class="btn btn-primary btn-sm"
          @click="startCreatePage('')"
        >
          <Plus class="h-3.5 w-3.5" />
          <span>新建文档</span>
        </button>
      </template>
    </PageHeader>

    <template v-if="selectedAppId === null">
      <div class="info-callout flex items-center gap-2">
        <Globe class="h-4 w-4 shrink-0 text-ink-brand" />
        <span>业务 Wiki 按应用隔离存储。请点击下方业务系统卡片进入对应文档库。</span>
      </div>
      <AppPicker mode="grid" empty-text="暂无已授权业务系统。" />
    </template>

    <template v-else>
      <div
        v-if="loadError"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-status-danger"
      >
        {{ loadError }}
      </div>

      <div class="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <WikiTreeSidebar
          v-model:search-query="searchQuery"
          v-model:category-filter="categoryFilter"
          :categories="WIKI_CATEGORIES"
          :loading-tree="loadingTree"
          :flat-tree-nodes="flatTreeNodes"
          :selected-page-id="selectedPage?.id ?? null"
          :is-viewing="editorMode === 'view'"
          @search="loadWikiTree()"
          @clear-search="clearSearchAndReload"
          @open-page="openWikiPage"
        />

        <div class="surface-card flex flex-col gap-4 p-5 lg:col-span-8">
          <WikiEditorPane
            v-if="editorMode === 'create' || editorMode === 'edit'"
            ref="editorRef"
            v-model:title="editForm.title"
            v-model:category="editForm.category"
            v-model:parent-id="editForm.parent_id"
            v-model:content-md="editForm.content_md"
            v-model:show-live-preview="showLivePreview"
            :mode="editorMode"
            :editing-title="selectedPage?.title ?? ''"
            :categories="WIKI_CATEGORIES"
            :parent-candidates="parentCandidatePages"
            :saving="savingPage"
            :uploading-image="uploadingImage"
            @save="saveWikiPage"
            @cancel="editorMode = 'view'"
            @upload-image="uploadAndInsertImage"
          />

          <WikiReaderPane
            v-else-if="selectedPage"
            :page="selectedPage"
            :loading="loadingPage"
            :can-write="canWriteWiki"
            :category-label="categoryLabel(selectedPage.category)"
            :category-tone="categoryTone(selectedPage.category)"
            @open-history="openVersionsModal"
            @new-child="startCreatePage"
            @edit="startEditPage"
            @delete="handleDeletePage"
          />

          <div v-else class="flex flex-col items-center justify-center gap-2 py-16 text-center text-xs text-ink-subtle">
            <BookOpen class="h-8 w-8 text-ink-brand" />
            <span>请选择左侧目录中的 Wiki 文档，或点击右上角「新建文档」开始编写业务知识库。</span>
          </div>
        </div>
      </div>
    </template>

    <WikiVersionsModal
      v-if="versionsModalOpen"
      :loading-versions="loadingVersions"
      :versions="wikiVersions"
      :preview-version="previewVersion"
      :current-version="selectedPage?.version"
      :can-write="canWriteWiki"
      :rolling-back="rollingBackVersion"
      @close="versionsModalOpen = false"
      @select-version="selectVersionPreview"
      @rollback="handleRollbackVersion"
    />
  </section>
</template>
