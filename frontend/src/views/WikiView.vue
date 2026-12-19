<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  BookOpen,
  Edit3,
  Eye,
  FilePlus2,
  FolderTree,
  Globe,
  History,
  ImagePlus,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
} from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import PageHeader from '@/components/PageHeader.vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import AppPicker from '@/components/shared/AppPicker.vue'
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
import { fmtTime } from '@/utils/time'

type EditorMode = 'view' | 'create' | 'edit'

interface FlattenedWikiNode {
  page: WikiPageItem
  depth: number
}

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
const wikiImageInputRef = ref<HTMLInputElement | null>(null)
const wikiTextareaRef = ref<HTMLTextAreaElement | null>(null)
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
    if (pageLatest.isCurrent(token)) {
      ui.notify((err as Error).message || '加载 Wiki 文档详情失败', 'error')
    }
  } finally {
    if (pageLatest.isCurrent(token)) {
      loadingPage.value = false
    }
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
    if (treeLatest.isCurrent(token)) {
      loadError.value = (err as Error).message || '加载业务 Wiki 目录失败'
    }
  } finally {
    if (treeLatest.isCurrent(token)) {
      loadingTree.value = false
    }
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

function cancelEditing(): void {
  editorMode.value = 'view'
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

function insertAtCursor(snippet: string): void {
  const el = wikiTextareaRef.value
  const current = editForm.content_md || ''
  if (!el || typeof el.selectionStart !== 'number') {
    editForm.content_md = current ? `${current}\n${snippet}\n` : `${snippet}\n`
    return
  }
  const start = el.selectionStart
  const end = el.selectionEnd ?? start
  editForm.content_md = `${current.slice(0, start)}${snippet}${current.slice(end)}`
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
    insertAtCursor(`\n![${file.name || 'wiki-image'}](${res.url})\n`)
    ui.notify('图片已上传并插入 Markdown 正文', 'success')
  } catch (err) {
    ui.notify((err as Error).message || '图片上传失败', 'error')
  } finally {
    uploadingImage.value = false
  }
}

function handleWikiImageFile(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) {
    void uploadAndInsertImage(file)
  }
  input.value = ''
}

function handleEditorPaste(event: ClipboardEvent): void {
  const items = event.clipboardData?.items
  if (!items) return
  for (const item of items) {
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const file = item.getAsFile()
      if (file) {
        event.preventDefault()
        void uploadAndInsertImage(file)
        return
      }
    }
  }
}

async function selectVersionPreview(ver: WikiPageVersionItem): Promise<void> {
  previewVersion.value = ver
  if (!selectedPage.value) return
  try {
    const full = await getWikiVersion(selectedPage.value.id, ver.version)
    if (previewVersion.value?.version === ver.version) {
      previewVersion.value = full
    }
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
    if (rows[0]) {
      await selectVersionPreview(rows[0])
    }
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
  if (selectedAppId.value) {
    void loadWikiTree()
  }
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

    <!-- Global View Prompt -->
    <template v-if="selectedAppId === null">
      <div class="info-callout flex items-center gap-2">
        <Globe class="h-4 w-4 shrink-0 text-ink-brand" />
        <span>业务 Wiki 按应用隔离存储。请点击下方业务系统卡片进入对应文档库。</span>
      </div>

      <AppPicker mode="grid" empty-text="暂无已授权业务系统。" />
    </template>

    <!-- App Wiki Workspace -->
    <template v-else>
      <div
        v-if="loadError"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-4 py-2 text-xs text-status-danger"
      >
        {{ loadError }}
      </div>

      <div class="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <!-- Left Tree & Search Panel -->
        <aside class="surface-card flex flex-col gap-3 p-3.5 lg:col-span-4">
          <!-- Full-Text Search -->
          <form class="flex items-center gap-1.5" @submit.prevent="loadWikiTree()">
            <div class="relative flex-1">
              <Search
                class="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-subtle"
              />
              <input
                v-model="searchQuery"
                type="search"
                data-testid="wiki-search-input"
                placeholder="全文检索标题与正文 (?q=)..."
                class="cyber-input w-full py-1.5 pl-8 pr-2.5 text-xs"
              />
            </div>
            <button type="submit" data-testid="wiki-search-btn" class="btn btn-secondary btn-sm">检索</button>
            <button v-if="searchQuery" type="button" class="btn btn-ghost btn-sm" @click="clearSearchAndReload">
              清空
            </button>
          </form>

          <!-- Category Filter Pills -->
          <div class="flex flex-wrap gap-1.5">
            <button
              type="button"
              class="rounded-control border px-2 py-1 text-[11px] font-medium"
              :class="
                categoryFilter === 'all'
                  ? 'border-brand-600 bg-brand-600 text-white'
                  : 'border-line bg-surface-raised text-ink-muted hover:text-ink-strong'
              "
              @click="categoryFilter = 'all'"
            >
              全部
            </button>
            <button
              v-for="cat in WIKI_CATEGORIES"
              :key="cat.value"
              type="button"
              :data-testid="`wiki-cat-${cat.value}`"
              class="rounded-control border px-2 py-1 text-[11px] font-medium"
              :class="
                categoryFilter === cat.value
                  ? 'border-brand-600 bg-brand-600 text-white'
                  : 'border-line bg-surface-raised text-ink-muted hover:text-ink-strong'
              "
              @click="categoryFilter = cat.value"
            >
              {{ cat.label }}
            </button>
          </div>

          <!-- Directory Tree -->
          <div class="border-t border-line pt-2.5">
            <div class="mb-2 flex items-center justify-between text-[11px] font-semibold text-ink-subtle">
              <span class="flex items-center gap-1">
                <FolderTree class="h-3.5 w-3.5" />
                文档目录树
              </span>
              <span class="tabular-mono">{{ flatTreeNodes.length }} 篇</span>
            </div>

            <div v-if="loadingTree && flatTreeNodes.length === 0" class="py-8 text-center text-xs text-ink-subtle">
              加载目录树中...
            </div>
            <div
              v-else-if="flatTreeNodes.length === 0"
              class="rounded-control border border-dashed border-line py-8 text-center text-xs text-ink-subtle"
            >
              暂无匹配的 Wiki 文档
            </div>
            <ul v-else class="max-h-[540px] space-y-1 overflow-y-auto">
              <li v-for="item in flatTreeNodes" :key="item.page.id">
                <button
                  type="button"
                  :data-testid="`wiki-tree-node-${item.page.id}`"
                  class="flex w-full items-center justify-between gap-2 rounded-control border py-2 pr-2.5 text-left text-xs transition-colors"
                  :style="{ paddingLeft: `${10 + item.depth * 14}px` }"
                  :class="
                    selectedPage?.id === item.page.id && editorMode === 'view'
                      ? 'border-brand-600/40 bg-brand-600/10 text-ink-strong'
                      : 'border-transparent text-ink hover:bg-surface-hover'
                  "
                  @click="openWikiPage(item.page.id)"
                >
                  <span class="truncate font-medium">{{ item.page.title }}</span>
                  <span class="tabular-mono shrink-0 text-[10px] text-ink-subtle">v{{ item.page.version }}</span>
                </button>
              </li>
            </ul>
          </div>
        </aside>

        <!-- Right Reader / Editor Pane -->
        <div class="surface-card flex flex-col gap-4 p-5 lg:col-span-8">
          <!-- Editor Mode (Create / Edit) -->
          <template v-if="editorMode === 'create' || editorMode === 'edit'">
            <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
              <h3 class="text-sm font-bold text-ink-strong">
                {{ editorMode === 'create' ? '新建业务 Wiki 文档' : `编辑文档：${selectedPage?.title}` }}
              </h3>
              <div class="flex items-center gap-2">
                <button type="button" class="btn btn-secondary btn-sm" @click="showLivePreview = !showLivePreview">
                  <Eye class="h-3.5 w-3.5" />
                  <span>{{ showLivePreview ? '隐藏实时预览' : '显示实时预览' }}</span>
                </button>
                <button type="button" class="btn btn-ghost btn-sm" @click="cancelEditing">取消</button>
                <button
                  type="button"
                  data-testid="wiki-save-btn"
                  class="btn btn-primary btn-sm"
                  :disabled="savingPage"
                  @click="saveWikiPage"
                >
                  {{ savingPage ? '保存中...' : '保存文档' }}
                </button>
              </div>
            </div>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div>
                <label class="mb-1 block text-xs font-medium text-ink-muted">文档标题 *</label>
                <input
                  v-model="editForm.title"
                  type="text"
                  data-testid="wiki-title-input"
                  placeholder="输入文档标题"
                  class="cyber-input w-full px-3 py-1.5 text-xs"
                />
              </div>
              <div>
                <label class="mb-1 block text-xs font-medium text-ink-muted">文档分类</label>
                <select
                  v-model="editForm.category"
                  data-testid="wiki-category-select"
                  class="cyber-input w-full px-3 py-1.5 text-xs"
                >
                  <option v-for="cat in WIKI_CATEGORIES" :key="cat.value" :value="cat.value">
                    {{ cat.label }}
                  </option>
                </select>
              </div>
              <div>
                <label class="mb-1 block text-xs font-medium text-ink-muted">父级页面（可选）</label>
                <select
                  v-model="editForm.parent_id"
                  data-testid="wiki-parent-select"
                  class="cyber-input w-full px-3 py-1.5 text-xs"
                >
                  <option value="">（顶级文档）</option>
                  <option v-for="item in parentCandidatePages" :key="item.page.id" :value="item.page.id">
                    {{ '— '.repeat(item.depth) }}{{ item.page.title }}
                  </option>
                </select>
              </div>
            </div>

            <div class="grid grid-cols-1 gap-4" :class="showLivePreview ? 'xl:grid-cols-2' : 'grid-cols-1'">
              <div>
                <div class="mb-1 flex items-center justify-between gap-2">
                  <label class="text-xs font-medium text-ink-muted">Markdown 正文（支持粘贴截图 / 代码高亮）</label>
                  <div class="flex items-center gap-1.5">
                    <input
                      ref="wikiImageInputRef"
                      type="file"
                      accept=".png,.jpg,.jpeg,.gif,.webp"
                      class="hidden"
                      @change="handleWikiImageFile"
                    />
                    <button
                      type="button"
                      data-testid="wiki-upload-image-btn"
                      class="btn btn-secondary btn-sm"
                      :disabled="uploadingImage"
                      @click="wikiImageInputRef?.click()"
                    >
                      <ImagePlus class="h-3.5 w-3.5" />
                      <span>{{ uploadingImage ? '上传中...' : '插入图片' }}</span>
                    </button>
                  </div>
                </div>
                <textarea
                  ref="wikiTextareaRef"
                  v-model="editForm.content_md"
                  rows="16"
                  data-testid="wiki-content-input"
                  class="cyber-input w-full px-3 py-2 font-mono text-xs"
                  placeholder="# 标题&#10;支持标题、列表、代码块、Mermaid、粘贴/上传截图"
                  @paste="handleEditorPaste"
                ></textarea>
              </div>
              <div v-if="showLivePreview" class="flex flex-col">
                <div class="mb-1 text-xs font-medium text-ink-muted">本地实时预览</div>
                <div class="flex-1 overflow-y-auto rounded-control border border-line bg-surface-raised p-4">
                  <SafeMarkdownView :content="editForm.content_md" />
                </div>
              </div>
            </div>
          </template>

          <!-- Reader Mode -->
          <template v-else-if="selectedPage">
            <div class="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-3">
              <div>
                <div class="flex flex-wrap items-center gap-2">
                  <StatusBadge
                    :tone="categoryTone(selectedPage.category)"
                    :label="categoryLabel(selectedPage.category)"
                  />
                  <span
                    class="tabular-mono rounded bg-surface-raised px-1.5 py-0.5 text-[11px] font-semibold text-ink-brand"
                  >
                    v{{ selectedPage.version }}
                  </span>
                  <span class="tabular-mono text-[11px] text-ink-subtle">{{ selectedPage.slug }}</span>
                </div>
                <h2 class="mt-2 text-lg font-bold text-ink-strong">{{ selectedPage.title }}</h2>
                <div class="mt-1 text-[11px] text-ink-muted">
                  最近更新人：<span class="font-semibold text-ink-strong">{{
                    selectedPage.updated_by || 'system'
                  }}</span>
                  · 更新时间：<span class="tabular-mono">{{ fmtTime(selectedPage.updated_at) }}</span>
                </div>
              </div>

              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  data-testid="wiki-history-btn"
                  class="btn btn-secondary btn-sm"
                  @click="openVersionsModal"
                >
                  <History class="h-3.5 w-3.5" />
                  <span>版本历史</span>
                </button>
                <template v-if="canWriteWiki">
                  <button
                    type="button"
                    data-testid="wiki-new-child-btn"
                    class="btn btn-secondary btn-sm"
                    @click="startCreatePage(selectedPage.id)"
                  >
                    <FilePlus2 class="h-3.5 w-3.5" />
                    <span>新建子页</span>
                  </button>
                  <button
                    type="button"
                    data-testid="wiki-edit-btn"
                    class="btn btn-primary btn-sm"
                    @click="startEditPage"
                  >
                    <Edit3 class="h-3.5 w-3.5" />
                    <span>编辑</span>
                  </button>
                  <button
                    type="button"
                    data-testid="wiki-delete-btn"
                    class="btn btn-danger btn-sm"
                    @click="handleDeletePage"
                  >
                    <Trash2 class="h-3.5 w-3.5" />
                    <span>删除</span>
                  </button>
                </template>
              </div>
            </div>

            <div v-if="loadingPage" class="py-10 text-center text-xs text-ink-subtle">加载文档内容中...</div>
            <div v-else class="rounded-card border border-line bg-surface-raised p-5">
              <SafeMarkdownView :content="selectedPage.content_md || ''" />
            </div>
          </template>

          <!-- Empty State -->
          <div v-else class="flex flex-col items-center justify-center gap-2 py-16 text-center text-xs text-ink-subtle">
            <BookOpen class="h-8 w-8 text-ink-brand" />
            <span>请选择左侧目录中的 Wiki 文档，或点击右上角「新建文档」开始编写业务知识库。</span>
          </div>
        </div>
      </div>
    </template>

    <!-- Wiki Version History Modal -->
    <BaseModal
      v-if="versionsModalOpen"
      title="Wiki 文档版本历史与回滚"
      width-class="max-w-3xl"
      @close="versionsModalOpen = false"
    >
      <div v-if="loadingVersions" class="py-8 text-center text-xs text-ink-muted">正在加载历史版本...</div>
      <div v-else-if="wikiVersions.length === 0" class="py-8 text-center text-xs text-ink-subtle">暂无版本快照</div>
      <div v-else class="grid grid-cols-1 gap-4 md:grid-cols-12">
        <div class="max-h-80 space-y-1.5 overflow-y-auto md:col-span-4">
          <button
            v-for="ver in wikiVersions"
            :key="ver.version"
            type="button"
            class="flex w-full flex-col rounded-control border p-2.5 text-left text-xs"
            :class="
              previewVersion?.version === ver.version
                ? 'border-brand-600 bg-brand-600/10'
                : 'border-line bg-surface-raised hover:bg-surface-hover'
            "
            @click="selectVersionPreview(ver)"
          >
            <div class="flex items-center justify-between">
              <span class="tabular-mono font-bold text-ink-strong">v{{ ver.version }}</span>
              <span class="text-[11px] text-ink-muted">{{ ver.updated_by || 'system' }}</span>
            </div>
            <div class="mt-0.5 truncate text-[11px] text-ink">{{ ver.title }}</div>
            <div class="tabular-mono mt-0.5 text-[10px] text-ink-subtle">{{ fmtTime(ver.created_at) }}</div>
          </button>
        </div>
        <div class="flex flex-col gap-2 md:col-span-8">
          <template v-if="previewVersion">
            <div class="flex items-center justify-between gap-2 border-b border-line pb-2">
              <span class="text-xs font-semibold text-ink-strong"
                >v{{ previewVersion.version }} · {{ previewVersion.title }}</span
              >
              <button
                v-if="canWriteWiki && previewVersion.version !== selectedPage?.version"
                type="button"
                data-testid="wiki-rollback-version-btn"
                class="btn btn-primary btn-sm"
                :disabled="rollingBackVersion"
                @click="handleRollbackVersion(previewVersion)"
              >
                <RotateCcw class="h-3.5 w-3.5" />
                <span>{{ rollingBackVersion ? '恢复中...' : '恢复此版本' }}</span>
              </button>
            </div>
            <div class="max-h-72 overflow-y-auto rounded-control border border-line bg-surface-raised p-3">
              <SafeMarkdownView :content="previewVersion.content_md" />
            </div>
          </template>
        </div>
      </div>
      <template #footer>
        <button type="button" class="btn btn-secondary btn-sm" @click="versionsModalOpen = false">关闭</button>
      </template>
    </BaseModal>
  </section>
</template>
