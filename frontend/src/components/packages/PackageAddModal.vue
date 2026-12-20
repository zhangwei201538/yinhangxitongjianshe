<script setup lang="ts">
import { reactive, ref } from 'vue'
import { HardDrive, Upload } from '@lucide/vue'
import BaseModal from '@/components/BaseModal.vue'
import { registerExternalPackage, uploadPackage, type PackageCategory } from '@/api/bankPlatform'
import { useUiStore } from '@/stores/ui'

type AddMode = 'upload' | 'external_url'

const MAX_UPLOAD_BYTES = 500 * 1024 * 1024

const props = defineProps<{
  categories: Array<{ value: PackageCategory; label: string }>
  defaultCategory: PackageCategory
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'submitted'): void
}>()

const ui = useUiStore()

const addMode = ref<AddMode>('external_url')
const submittingAdd = ref(false)
const addError = ref('')
const selectedFile = ref<File | null>(null)
const addForm = reactive({
  name: '',
  category: props.defaultCategory,
  version: '',
  os_arch: 'linux-x86_64',
  external_url: '',
  file_size: '',
  sha256: '',
  is_baseline: false,
  release_notes: '',
})

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  selectedFile.value = file
  if (file && file.size > MAX_UPLOAD_BYTES) {
    addError.value = '直传文件超过 500MB 上限，请切换为大文件内网/NAS 地址登记模式'
  } else {
    addError.value = ''
  }
}

async function submitAddPackage(): Promise<void> {
  if (submittingAdd.value) return
  addError.value = ''
  if (!addForm.name.trim() || !addForm.version.trim()) {
    addError.value = '请填写软件名称与版本号'
    return
  }

  submittingAdd.value = true
  try {
    if (addMode.value === 'upload') {
      if (!selectedFile.value) {
        addError.value = '请选择待上传的安装包文件'
        return
      }
      if (selectedFile.value.size > MAX_UPLOAD_BYTES) {
        addError.value = '直传文件超过 500MB 上限，请使用内网/NAS 地址登记模式'
        return
      }
      await uploadPackage(selectedFile.value, {
        name: addForm.name.trim(),
        category: addForm.category,
        version: addForm.version.trim(),
        os_arch: addForm.os_arch.trim() || 'linux-x86_64',
        is_baseline: addForm.is_baseline,
        release_notes: addForm.release_notes.trim(),
      })
      ui.notify('软件包流式上传成功并已自动计算 SHA256', 'success')
    } else {
      if (!addForm.external_url.trim()) {
        addError.value = '请填写内网制品库 / NAS 下载地址'
        return
      }
      const parsedSize = Number(addForm.file_size)
      await registerExternalPackage({
        name: addForm.name.trim(),
        category: addForm.category,
        version: addForm.version.trim(),
        os_arch: addForm.os_arch.trim() || 'linux-x86_64',
        external_url: addForm.external_url.trim(),
        file_size: Number.isFinite(parsedSize) && parsedSize >= 0 ? parsedSize : 0,
        sha256: addForm.sha256.trim(),
        is_baseline: addForm.is_baseline,
        release_notes: addForm.release_notes.trim(),
      })
      ui.notify('大文件内网地址登记成功', 'success')
    }
    emit('submitted')
  } catch (err) {
    addError.value = (err as Error).message || '入库失败'
  } finally {
    submittingAdd.value = false
  }
}
</script>

<template>
  <BaseModal
    title="登记或上传软件包至内网制品库"
    width-class="max-w-xl"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <div data-testid="pkg-add-modal" class="space-y-3 text-ink">
      <div class="result-tabs w-full" role="tablist" aria-label="制品入库模式切换">
        <button
          type="button"
          role="tab"
          data-testid="pkg-mode-upload"
          class="result-tab flex flex-1 items-center justify-center gap-1.5"
          :class="{ 'result-tab-active': addMode === 'upload' }"
          @click="addMode = 'upload'"
        >
          <Upload class="h-3.5 w-3.5" />
          <span>直传安装包 (≤ 500MB)</span>
        </button>
        <button
          type="button"
          role="tab"
          data-testid="pkg-mode-external"
          class="result-tab flex flex-1 items-center justify-center gap-1.5"
          :class="{ 'result-tab-active': addMode === 'external_url' }"
          @click="addMode = 'external_url'"
        >
          <HardDrive class="h-3.5 w-3.5" />
          <span>大文件内网地址登记 (NAS/Nexus)</span>
        </button>
      </div>

      <div
        v-if="addError"
        role="alert"
        class="rounded-control border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-status-danger"
      >
        {{ addError }}
      </div>

      <form id="pkg-add-form" class="space-y-3" @submit.prevent="submitAddPackage">
        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">软件名称 *</label>
            <input
              v-model="addForm.name"
              type="text"
              data-testid="pkg-form-name"
              placeholder="如 达梦数据库 DM8 / JDK 17"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">所属分类 *</label>
            <select
              v-model="addForm.category"
              data-testid="pkg-form-category"
              class="cyber-input w-full px-3 py-1.5 text-xs"
            >
              <option v-for="cat in categories" :key="cat.value" :value="cat.value">
                {{ cat.label }}
              </option>
            </select>
          </div>
        </div>

        <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">版本号 *</label>
            <input
              v-model="addForm.version"
              type="text"
              data-testid="pkg-form-version"
              placeholder="如 8.1.3.140 / 17.0.12"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted">适用系统/架构</label>
            <input
              v-model="addForm.os_arch"
              type="text"
              data-testid="pkg-form-arch"
              placeholder="linux-x86_64 / linux-arm64 / windows-x86_64"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
        </div>

        <div v-if="addMode === 'upload'" class="rounded-control border border-line bg-surface-raised p-3">
          <label class="mb-1 block text-xs font-medium text-ink-muted"
            >选择本地安装包（流式写入并自动计算 SHA256） *</label
          >
          <input
            type="file"
            data-testid="pkg-file-input"
            class="block w-full text-xs text-ink"
            @change="onFileChange"
          />
          <p v-if="selectedFile" class="tabular-mono mt-1 text-[11px] text-ink-subtle">
            已选: {{ selectedFile.name }} ({{ formatBytes(selectedFile.size) }})
          </p>
        </div>

        <div v-else class="space-y-3 rounded-control border border-line bg-surface-raised p-3">
          <div>
            <label class="mb-1 block text-xs font-medium text-ink-muted"
              >内网 / NAS / Nexus 下载地址 (http/https/smb/nas) *</label
            >
            <input
              v-model="addForm.external_url"
              type="text"
              data-testid="pkg-external-url-input"
              placeholder="https://repo.bank.internal/db/dm8_x86.iso"
              class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
            />
          </div>
          <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div class="sm:col-span-2">
              <label class="mb-1 block text-xs font-medium text-ink-muted">SHA256 校验值</label>
              <input
                v-model="addForm.sha256"
                type="text"
                data-testid="pkg-sha256-input"
                placeholder="64 位十六进制 SHA256"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              />
            </div>
            <div>
              <label class="mb-1 block text-xs font-medium text-ink-muted">文件大小 (字节)</label>
              <input
                v-model="addForm.file_size"
                type="number"
                min="0"
                placeholder="可选"
                class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
              />
            </div>
          </div>
        </div>

        <label class="flex cursor-pointer items-center gap-2 text-xs text-ink">
          <input v-model="addForm.is_baseline" type="checkbox" class="rounded border-line" />
          <span>标记为行内推荐基线版本</span>
        </label>

        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">版本说明 / 升级注意事项</label>
          <textarea
            v-model="addForm.release_notes"
            rows="2"
            placeholder="简述安全补丁内容、基线要求或适用系统"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          ></textarea>
        </div>
      </form>
    </div>
    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="submit"
        form="pkg-add-form"
        data-testid="pkg-submit-btn"
        class="btn btn-primary btn-sm"
        :disabled="submittingAdd"
      >
        {{ submittingAdd ? '提交中...' : addMode === 'upload' ? '开始上传入库' : '登记内网地址' }}
      </button>
    </template>
  </BaseModal>
</template>
