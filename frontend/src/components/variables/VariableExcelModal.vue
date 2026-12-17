<script setup lang="ts">
import { ref } from 'vue'
import BaseModal from '@/components/BaseModal.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ErrorBanner from '@/components/shared/ErrorBanner.vue'
import {
  commitVariablesExcelImport,
  type ExcelImportPreviewResponse,
  type ExcelPreviewRow,
} from '@/api/bankPlatform'
import { useUiStore } from '@/stores/ui'

type PreviewRowLike = ExcelPreviewRow & {
  row_num?: number
  error?: string | null
  target_node_id?: number | null
  paas_group?: string
  is_secret?: boolean
}

const props = defineProps<{
  preview: ExcelImportPreviewResponse
}>()

const emit = defineEmits<{
  (event: 'close'): void
  (event: 'committed'): void
}>()

const ui = useUiStore()
const commitReason = ref('')
const ignoreErrors = ref(false)
const committing = ref(false)
const commitError = ref('')

function previewRowNumber(row: PreviewRowLike): number {
  return row.row_num ?? row.row_number
}

function previewRowMessage(row: PreviewRowLike): string {
  return row.error ?? row.message ?? ''
}

function previewActionMeta(action: string): { label: string; tone: 'success' | 'info' | 'neutral' | 'danger' } {
  if (action === 'add') return { label: '新增', tone: 'success' }
  if (action === 'update') return { label: '修改', tone: 'info' }
  if (action === 'skip') return { label: '跳过', tone: 'neutral' }
  return { label: '报错', tone: 'danger' }
}

async function handleCommitExcel(): Promise<void> {
  if (committing.value) return
  commitError.value = ''
  if (props.preview.scope_type === 'env' && props.preview.scope_ref === 'prod') {
    if (!commitReason.value.trim()) {
      commitError.value = '生产环境 (prod) 批量导入必须填写变更原因'
      return
    }
    const confirmed = await ui.confirmDialog({
      title: '生产环境 (PROD) Excel 批量导入二次确认',
      message: `即将在生产环境 (PROD) 提交 Excel 变量变更（新增 ${props.preview.summary.add} 条，更新 ${props.preview.summary.update} 条）。\n变更原因：${commitReason.value.trim()}`,
      confirmText: '确认提交 PROD 批量导入',
      danger: true,
    })
    if (!confirmed) return
  }
  committing.value = true
  try {
    const res = await commitVariablesExcelImport({
      preview_token: props.preview.preview_token,
      change_reason: commitReason.value.trim(),
      ignore_errors: ignoreErrors.value,
    })
    ui.notify(
      `Excel 导入成功：新增 ${res.added_count} 条，更新 ${res.updated_count} 条，跳过 ${res.skipped_count} 条`,
      'success',
    )
    emit('committed')
  } catch (err) {
    commitError.value = (err as Error).message || '确认导入失败'
  } finally {
    committing.value = false
  }
}
</script>

<template>
  <BaseModal
    title="Excel 变量批量导入预检 (Diff)"
    width-class="max-w-4xl"
    :close-on-overlay="false"
    @close="emit('close')"
  >
    <div data-testid="excel-preview-modal" class="space-y-3 text-ink">
      <div class="flex flex-wrap items-center justify-between gap-2 rounded-control border border-line bg-surface-raised px-3 py-2 text-xs">
        <div>
          文件：<span class="font-semibold text-ink-strong">{{ preview.filename }}</span>
          <span class="ml-2 text-ink-subtle">
            目标作用域：<span class="tabular-mono">{{ preview.scope_type }}:{{ preview.scope_ref }}</span>
          </span>
        </div>
        <div class="flex flex-wrap items-center gap-2 tabular-mono text-[11px]">
          <span>总计 {{ preview.summary.total }}</span>
          <span class="status-badge status-badge-success">新增 {{ preview.summary.add }}</span>
          <span class="status-badge status-badge-info">修改 {{ preview.summary.update }}</span>
          <span class="status-badge status-badge-neutral">跳过 {{ preview.summary.skip }}</span>
          <span v-if="preview.summary.error > 0" class="status-badge status-badge-danger">
            报错 {{ preview.summary.error }}
          </span>
        </div>
      </div>

      <ErrorBanner :message="commitError" />

      <div class="max-h-72 overflow-y-auto rounded-card border border-line">
        <table class="w-full text-left text-xs">
          <thead class="sticky top-0 border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-3 py-2">行号</th>
              <th class="px-3 py-2">变更动作</th>
              <th class="px-3 py-2">变量 Key</th>
              <th class="px-3 py-2">类型 / 层级</th>
              <th class="px-3 py-2">原值</th>
              <th class="px-3 py-2">新值</th>
              <th class="px-3 py-2">说明 / 错误详情</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr
              v-for="row in (preview.rows as PreviewRowLike[])"
              :key="`${previewRowNumber(row)}-${row.key}`"
              :data-testid="`excel-preview-row-${previewRowNumber(row)}`"
              :class="row.action === 'error' ? 'bg-rose-500/5' : ''"
            >
              <td class="tabular-mono px-3 py-2 text-ink-subtle">#{{ previewRowNumber(row) }}</td>
              <td class="px-3 py-2">
                <StatusBadge
                  :tone="previewActionMeta(row.action).tone"
                  :label="previewActionMeta(row.action).label"
                />
              </td>
              <td class="tabular-mono px-3 py-2 font-semibold text-ink-strong">{{ row.key }}</td>
              <td class="px-3 py-2 text-[11px] text-ink-muted">
                {{ row.var_type || '—' }} / {{ row.level || '—' }}
              </td>
              <td class="tabular-mono max-w-[140px] truncate px-3 py-2 text-ink-muted">
                {{ row.old_value ?? '—' }}
              </td>
              <td class="tabular-mono max-w-[140px] truncate px-3 py-2 text-ink">
                {{ row.new_value ?? '—' }}
              </td>
              <td class="px-3 py-2 text-[11px]" :class="row.action === 'error' ? 'text-status-danger' : 'text-ink-subtle'">
                {{ previewRowMessage(row) || (row.action === 'skip' ? '未变化 / 保留加密态' : '校验通过') }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label class="mb-1 block text-xs font-medium text-ink-muted">
            导入变更原因 {{ preview.scope_type === 'env' && preview.scope_ref === 'prod' ? '*' : '(可选)' }}
          </label>
          <input
            v-model="commitReason"
            type="text"
            data-testid="excel-commit-reason-input"
            placeholder="填写工单号或变量调整原因"
            class="cyber-input w-full px-3 py-1.5 text-xs"
          />
        </div>
        <div class="flex items-end">
          <label
            v-if="preview.summary.error > 0"
            class="flex cursor-pointer items-center gap-2 rounded-control border border-line bg-surface-raised px-3 py-1.5 text-xs text-ink"
          >
            <input
              v-model="ignoreErrors"
              type="checkbox"
              data-testid="excel-ignore-errors-checkbox"
              class="accent-brand-600"
            />
            <span>忽略 {{ preview.summary.error }} 条错误行并提交有效变更</span>
          </label>
        </div>
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn btn-secondary btn-sm" @click="emit('close')">取消</button>
      <button
        type="button"
        data-testid="excel-commit-btn"
        class="btn btn-primary btn-sm"
        :disabled="(preview.summary.error > 0 && !ignoreErrors) || committing"
        @click="handleCommitExcel"
      >
        {{ committing ? '提交导入中...' : '确认导入' }}
      </button>
    </template>
  </BaseModal>
</template>
