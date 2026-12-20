<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, ApiError } from '@/api/client'
import { useUiStore } from '@/stores/ui'

interface SftpEntry {
  name: string
  path: string
  is_dir: boolean
  size: number
  mtime?: string
}

const props = defineProps<{
  open: boolean
  assetId: number | null
  hostname: string
}>()

const emit = defineEmits<{
  (e: 'close'): void
}>()

const ui = useUiStore()
const currentPath = ref('/tmp')
const entries = ref<SftpEntry[]>([])
const loading = ref(false)
const unavailableMessage = ref('')
const uploadProgress = ref<number | null>(null)
const fileInput = ref<HTMLInputElement | null>(null)

async function loadDir(targetPath = currentPath.value): Promise<void> {
  if (!props.assetId) return
  loading.value = true
  unavailableMessage.value = ''
  try {
    const res = await api.get<{ path?: string; entries?: SftpEntry[]; items?: SftpEntry[] }>(
      `/ssh/${props.assetId}/sftp/list?path=${encodeURIComponent(targetPath)}`,
      { timeoutMs: 8000 },
    )
    currentPath.value = res.path || targetPath
    entries.value = Array.isArray(res.entries) ? res.entries : Array.isArray(res.items) ? res.items : []
  } catch (err) {
    const status = err instanceof ApiError ? err.status : 0
    if (status === 404 || status === 405 || status === 501) {
      unavailableMessage.value = '后端 SFTP 传输接口未就绪（待联调 /api/v1/ssh/{asset_id}/sftp/*）。'
    } else {
      unavailableMessage.value = (err as Error).message || '读取目录失败'
    }
    entries.value = []
  } finally {
    loading.value = false
  }
}

async function handleDownload(entry: SftpEntry): Promise<void> {
  if (!props.assetId || entry.is_dir) return
  try {
    await api.download(`/ssh/${props.assetId}/sftp/download?path=${encodeURIComponent(entry.path)}`, entry.name)
    ui.notify(`已发起下载：${entry.name}（操作已计入审计）`, 'info')
  } catch (err) {
    ui.notify((err as Error).message || '文件下载失败', 'error')
  }
}

async function handleUploadChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || !props.assetId) return
  uploadProgress.value = 15
  try {
    const form = new FormData()
    form.append('path', currentPath.value)
    form.append('file', file)
    await api.postFormData(`/ssh/${props.assetId}/sftp/upload`, form, { timeoutMs: 30000 })
    uploadProgress.value = 100
    ui.notify(`已上传 ${file.name} 至 ${currentPath.value}（已写入审计日志）`, 'success')
    await loadDir(currentPath.value)
  } catch (err) {
    ui.notify((err as Error).message || '文件上传失败（请确认后端 SFTP 接口已启用）', 'error')
  } finally {
    uploadProgress.value = null
    if (fileInput.value) fileInput.value.value = ''
  }
}

watch(
  () => [props.open, props.assetId],
  ([open]) => {
    if (open && props.assetId) {
      void loadDir(currentPath.value)
    }
  },
)
</script>

<template>
  <div
    v-if="props.open"
    class="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l border-line bg-surface shadow-overlay"
    role="dialog"
    aria-label="SFTP 文件传输抽屉"
    data-testid="ssh-sftp-drawer"
  >
    <div class="flex items-center justify-between border-b border-line px-4 py-3">
      <div>
        <h3 class="text-sm font-semibold text-ink-strong">SFTP 文件传输 · {{ props.hostname || '未选择主机' }}</h3>
        <p class="text-[11px] text-ink-muted">全部上传 / 下载行为自动记录审计日志</p>
      </div>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">关闭</button>
    </div>

    <div class="flex items-center gap-1.5 border-b border-line p-3">
      <input
        v-model="currentPath"
        class="cyber-input min-w-0 flex-1 rounded-control px-2 py-1 font-mono text-xs"
        placeholder="/tmp"
      />
      <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadDir(currentPath)">
        浏览
      </button>
      <label class="btn btn-primary btn-sm cursor-pointer">
        上传
        <input ref="fileInput" type="file" class="hidden" @change="handleUploadChange" />
      </label>
    </div>

    <div v-if="uploadProgress !== null" class="border-b border-line px-4 py-2 text-xs text-ink-muted">
      正在上传文件… {{ uploadProgress }}%
    </div>

    <div class="flex-1 overflow-y-auto p-3">
      <div
        v-if="unavailableMessage"
        class="rounded-control border border-status-warning bg-amber-500/10 p-3 text-xs text-ink-strong"
        data-testid="sftp-unavailable-hint"
      >
        {{ unavailableMessage }}
      </div>
      <div v-else-if="loading" class="py-8 text-center text-xs text-ink-muted">正在读取远端目录…</div>
      <div v-else-if="entries.length === 0" class="py-8 text-center text-xs text-ink-muted">当前目录为空</div>
      <ul v-else class="space-y-1.5">
        <li
          v-for="entry in entries"
          :key="entry.path"
          class="flex items-center justify-between gap-2 rounded-control border border-line px-2.5 py-2 text-xs"
        >
          <button
            type="button"
            class="min-w-0 flex-1 truncate text-left font-mono text-ink-strong"
            @click="entry.is_dir ? loadDir(entry.path) : handleDownload(entry)"
          >
            {{ entry.is_dir ? '📁' : '📄' }} {{ entry.name }}
          </button>
          <span class="shrink-0 font-mono text-[11px] text-ink-muted">{{
            entry.is_dir ? 'DIR' : `${entry.size}B`
          }}</span>
          <button
            v-if="!entry.is_dir"
            type="button"
            class="btn btn-secondary btn-sm shrink-0"
            @click="handleDownload(entry)"
          >
            下载
          </button>
        </li>
      </ul>
    </div>
  </div>
</template>
