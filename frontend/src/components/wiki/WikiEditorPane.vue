<script setup lang="ts">
import { ref } from 'vue'
import { Eye, ImagePlus } from '@lucide/vue'
import SafeMarkdownView from '@/components/SafeMarkdownView.vue'
import type { WikiCategory } from '@/api/bankPlatform'
import type { FlattenedWikiNode } from '@/components/wiki/WikiTreeSidebar.vue'

const props = defineProps<{
  mode: 'create' | 'edit'
  editingTitle: string
  categories: Array<{ value: WikiCategory; label: string }>
  parentCandidates: FlattenedWikiNode[]
  title: string
  category: WikiCategory
  parentId: number | ''
  contentMd: string
  saving: boolean
  uploadingImage: boolean
  showLivePreview: boolean
}>()

const emit = defineEmits<{
  (e: 'update:title', value: string): void
  (e: 'update:category', value: WikiCategory): void
  (e: 'update:parentId', value: number | ''): void
  (e: 'update:contentMd', value: string): void
  (e: 'update:showLivePreview', value: boolean): void
  (e: 'save'): void
  (e: 'cancel'): void
  (e: 'uploadImage', file: File): void
}>()

const wikiImageInputRef = ref<HTMLInputElement | null>(null)
const wikiTextareaRef = ref<HTMLTextAreaElement | null>(null)

function insertAtCursor(snippet: string): void {
  const el = wikiTextareaRef.value
  const current = props.contentMd || ''
  if (!el || typeof el.selectionStart !== 'number') {
    emit('update:contentMd', current ? `${current}\n${snippet}\n` : `${snippet}\n`)
    return
  }
  const start = el.selectionStart
  const end = el.selectionEnd ?? start
  emit('update:contentMd', `${current.slice(0, start)}${snippet}${current.slice(end)}`)
}

defineExpose({ insertAtCursor })

function handleWikiImageFile(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (file) emit('uploadImage', file)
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
        emit('uploadImage', file)
        return
      }
    }
  }
}

function handleParentChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value
  emit('update:parentId', raw === '' ? '' : Number(raw))
}
</script>

<template>
  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
    <h3 class="text-sm font-bold text-ink-strong">
      {{ mode === 'create' ? '新建业务 Wiki 文档' : `编辑文档：${editingTitle}` }}
    </h3>
    <div class="flex items-center gap-2">
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('update:showLivePreview', !showLivePreview)">
        <Eye class="h-3.5 w-3.5" />
        <span>{{ showLivePreview ? '隐藏实时预览' : '显示实时预览' }}</span>
      </button>
      <button type="button" class="btn btn-ghost btn-sm" @click="emit('cancel')">取消</button>
      <button
        type="button"
        data-testid="wiki-save-btn"
        class="btn btn-primary btn-sm"
        :disabled="saving"
        @click="emit('save')"
      >
        {{ saving ? '保存中...' : '保存文档' }}
      </button>
    </div>
  </div>

  <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
    <div>
      <label class="mb-1 block text-xs font-medium text-ink-muted">文档标题 *</label>
      <input
        :value="title"
        type="text"
        data-testid="wiki-title-input"
        placeholder="输入文档标题"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @input="emit('update:title', ($event.target as HTMLInputElement).value)"
      />
    </div>
    <div>
      <label class="mb-1 block text-xs font-medium text-ink-muted">文档分类</label>
      <select
        :value="category"
        data-testid="wiki-category-select"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="emit('update:category', ($event.target as HTMLSelectElement).value as WikiCategory)"
      >
        <option v-for="cat in categories" :key="cat.value" :value="cat.value">
          {{ cat.label }}
        </option>
      </select>
    </div>
    <div>
      <label class="mb-1 block text-xs font-medium text-ink-muted">父级页面（可选）</label>
      <select
        :value="parentId"
        data-testid="wiki-parent-select"
        class="cyber-input w-full px-3 py-1.5 text-xs"
        @change="handleParentChange"
      >
        <option value="">（顶级文档）</option>
        <option v-for="item in parentCandidates" :key="item.page.id" :value="item.page.id">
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
        :value="contentMd"
        rows="16"
        data-testid="wiki-content-input"
        class="cyber-input w-full px-3 py-2 font-mono text-xs"
        placeholder="# 标题&#10;支持标题、列表、代码块、Mermaid、粘贴/上传截图"
        @input="emit('update:contentMd', ($event.target as HTMLTextAreaElement).value)"
        @paste="handleEditorPaste"
      ></textarea>
    </div>
    <div v-if="showLivePreview" class="flex flex-col">
      <div class="mb-1 text-xs font-medium text-ink-muted">本地实时预览</div>
      <div class="flex-1 overflow-y-auto rounded-control border border-line bg-surface-raised p-4">
        <SafeMarkdownView :content="contentMd" />
      </div>
    </div>
  </div>
</template>
