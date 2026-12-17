<script setup lang="ts">
import { computed } from 'vue'
import { Download, Lock, PackageCheck, RefreshCw } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import ReleaseAuditHistoryPanel from '@/components/release/ReleaseAuditHistoryPanel.vue'
import { exportReleaseBundle, type PipelineRunItem, type ReleaseBundleItem } from '@/api/bankPlatform'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

export interface VariableManualChange {
  key: string
  change_type: string
  var_type: string
  level: string
  old_value: string | null
  new_value: string | null
  description?: string
}

export type BundleDetailLike = ReleaseBundleItem & {
  integrity_valid?: boolean
  is_frozen?: boolean
  change_content?: {
    version_ref?: string
    change_summary?: string
    change_doc?: string
    qa_diff_verdict?: string
    qa_signed_by?: string
    qa_signed_at?: string
  }
  artifact_media?: {
    container_image?: {
      image_ref?: string
      image_name?: string
      image_tag?: string
      image_digest?: string
      git_commit?: string
    }
    package_media?: Array<Record<string, unknown>>
  }
  variable_manual?: {
    summary?: { added?: number; modified?: number; deleted?: number; total?: number }
    changes?: {
      added?: VariableManualChange[]
      modified?: VariableManualChange[]
      deleted?: VariableManualChange[]
    }
  }
}

const props = defineProps<{
  bundleMode: 'bundles' | 'audits'
  bundles: BundleDetailLike[]
  pipelineRuns: PipelineRunItem[]
  selectedBundle: BundleDetailLike | null
  loadingBundles: boolean
}>()

const emit = defineEmits<{
  (event: 'update:bundleMode', value: 'bundles' | 'audits'): void
  (event: 'refresh'): void
  (event: 'selectBundle', id: number): void
  (event: 'reaudit', payload: { service: string; pipeline?: string }): void
}>()

const ui = useUiStore()

function integrityMeta(valid: boolean | null | undefined, compact = false): {
  tone: 'success' | 'danger' | 'neutral'
  label: string
} {
  if (valid === true) return { tone: 'success', label: compact ? '通过' : '完整性校验：通过' }
  if (valid === false) return { tone: 'danger', label: compact ? '失败' : '完整性校验：失败' }
  return { tone: 'neutral', label: compact ? '未校验' : '完整性校验：未校验' }
}

function isSimulatedBundle(b: BundleDetailLike): boolean {
  return b.mode === 'simulation' || b.execution_mode === 'simulation' || b.simulated === true
}

function qaDiffMeta(verdict: string | undefined): {
  tone: 'success' | 'warning' | 'danger' | 'neutral'
  label: string
} {
  if (verdict === 'PASS') return { tone: 'success', label: '二次比对: PASS' }
  if (verdict === 'WARN') return { tone: 'warning', label: '二次比对: WARN' }
  if (verdict === 'BLOCK') return { tone: 'danger', label: '二次比对: BLOCK' }
  return { tone: 'neutral', label: '未执行比对' }
}

async function handleExportBundle(bundleId: number): Promise<void> {
  try {
    await exportReleaseBundle(bundleId)
  } catch (err) {
    ui.notify((err as Error).message || '导出冻结发布包 JSON 失败', 'error')
  }
}

const bundleManualRows = computed<VariableManualChange[]>(() => {
  const ch = props.selectedBundle?.variable_manual?.changes
  if (!ch) return []
  return [...(ch.added ?? []), ...(ch.modified ?? []), ...(ch.deleted ?? [])]
})

const bundleChangeSummary = computed(() =>
  props.selectedBundle?.change_content?.change_summary || props.selectedBundle?.change_summary || '—',
)

const bundleChangeDoc = computed(() =>
  props.selectedBundle?.change_content?.change_doc || props.selectedBundle?.change_doc || '',
)

const bundlePackageMedia = computed<Array<Record<string, unknown>>>(() =>
  props.selectedBundle?.artifact_media?.package_media ?? props.selectedBundle?.package_media ?? [],
)
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center gap-2">
      <button
        type="button"
        data-testid="bundle-mode-frozen"
        class="btn btn-sm"
        :class="bundleMode === 'bundles' ? 'btn-primary' : 'btn-secondary'"
        @click="emit('update:bundleMode', 'bundles')"
      >
        冻结发布包 (ReleaseBundle)
      </button>
      <button
        type="button"
        data-testid="bundle-mode-audits"
        class="btn btn-sm"
        :class="bundleMode === 'audits' ? 'btn-primary' : 'btn-secondary'"
        @click="emit('update:bundleMode', 'audits')"
      >
        AI 审核历史记录
      </button>
    </div>

    <ReleaseAuditHistoryPanel v-if="bundleMode === 'audits'" @reaudit="(p) => emit('reaudit', p)" />
    <div v-else class="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <!-- Frozen Bundles & Pipeline Runs List -->
      <div class="surface-card flex flex-col gap-3 p-4 lg:col-span-4">
        <div class="flex items-center justify-between border-b border-line pb-2">
          <h3 class="text-xs font-semibold text-ink-strong">已冻结发布包 (ReleaseBundle)</h3>
          <button type="button" class="btn btn-ghost btn-sm" :disabled="loadingBundles" @click="emit('refresh')">
            <RefreshCw class="h-3.5 w-3.5" />
          </button>
        </div>

        <div v-if="bundles.length === 0" class="py-8 text-center text-xs text-ink-subtle">
          暂无冻结发布包，请先完成测试签核冻结。
        </div>
        <div v-else class="max-h-96 space-y-2 overflow-y-auto">
          <button
            v-for="b in bundles"
            :key="b.id"
            type="button"
            class="flex w-full flex-col gap-1 rounded-control border p-2.5 text-left transition-colors"
            :class="
              selectedBundle?.id === b.id
                ? 'border-brand-600 bg-brand-50/60 dark:bg-brand-950/30'
                : 'border-line bg-surface-raised hover:bg-surface-hover'
            "
            @click="emit('selectBundle', b.id)"
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="tabular-mono text-xs font-bold text-ink-strong">
                  #{{ b.id }} · {{ b.version_ref }}
                </span>
                <StatusBadge v-if="isSimulatedBundle(b)" tone="warning" label="演练" />
              </div>
              <StatusBadge
                :tone="integrityMeta(b.integrity_valid, true).tone"
                :label="integrityMeta(b.integrity_valid, true).label"
              />
            </div>
            <div class="tabular-mono truncate text-[10px] text-ink-subtle">
              bundle_sha256: {{ b.bundle_sha256 }}
            </div>
            <div class="text-[11px] text-ink-muted">
              QA 签核：{{ b.qa_signed_by || '—' }} · {{ fmtTime(b.qa_signed_at || b.created_at) }}
            </div>
          </button>
        </div>

        <!-- Pipeline Runs Summary -->
        <div v-if="pipelineRuns.length > 0" class="border-t border-line pt-3">
          <div class="mb-2 text-xs font-semibold text-ink-strong">最近流水线运行记录</div>
          <div class="max-h-48 space-y-1.5 overflow-y-auto">
            <div
              v-for="run in pipelineRuns"
              :key="run.id"
              class="flex items-center justify-between rounded-control border border-line bg-surface-raised px-2.5 py-1.5 text-[11px]"
            >
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="tabular-mono font-semibold text-ink-strong">#{{ run.id }} {{ run.version_ref }}</span>
                <StatusBadge v-if="run.execution_mode === 'simulation'" tone="warning" label="演练" />
                <span class="text-ink-subtle">{{ run.status }}</span>
              </div>
              <button
                v-if="run.bundle_id"
                type="button"
                class="text-ink-brand underline"
                @click="emit('selectBundle', run.bundle_id)"
              >
                查看冻结包 #{{ run.bundle_id }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- Frozen Bundle 3 Mandatory Sections Detail -->
      <div class="surface-card space-y-4 p-4 lg:col-span-8">
        <div v-if="!selectedBundle" class="py-12 text-center text-xs text-ink-subtle">
          请从左侧选择一个冻结发布包查看三大强制件详情。
        </div>
        <template v-else>
          <!-- Integrity Header -->
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
            <div>
              <div class="flex flex-wrap items-center gap-2">
                <Lock class="h-4 w-4 text-status-success" />
                <h3 class="text-sm font-bold text-ink-strong">
                  冻结发布包 #{{ selectedBundle.id }} · <span class="tabular-mono">{{ selectedBundle.version_ref }}</span>
                </h3>
                <StatusBadge v-if="isSimulatedBundle(selectedBundle)" tone="warning" label="演练" />
                <StatusBadge
                  :tone="integrityMeta(selectedBundle.integrity_valid).tone"
                  :label="integrityMeta(selectedBundle.integrity_valid).label"
                />
              </div>
              <div class="tabular-mono mt-1 break-all text-[11px] text-ink-subtle">
                bundle_sha256: {{ selectedBundle.bundle_sha256 }}
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-3">
              <div class="text-right text-[11px] text-ink-muted">
                <div>QA 签核人：{{ selectedBundle.qa_signed_by || '—' }}</div>
                <div>签核时间：{{ fmtTime(selectedBundle.qa_signed_at) }}</div>
              </div>
              <button
                type="button"
                data-testid="export-bundle-json-btn"
                class="btn btn-secondary btn-sm"
                @click="handleExportBundle(selectedBundle.id)"
              >
                <Download class="h-3.5 w-3.5" />
                <span>导出 JSON</span>
              </button>
            </div>
          </div>

          <!-- 3 Mandatory Sections -->
          <div class="space-y-4">
            <!-- ① 变量修改手册 -->
            <div class="rounded-card border border-line bg-surface-raised p-3.5">
              <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h4 class="text-xs font-bold text-ink-strong">① 变量修改手册</h4>
                <div class="flex gap-1.5 text-[11px] tabular-mono">
                  <span class="status-badge status-badge-success">
                    新增 {{ selectedBundle.variable_manual?.summary?.added ?? 0 }}
                  </span>
                  <span class="status-badge status-badge-info">
                    修改 {{ selectedBundle.variable_manual?.summary?.modified ?? 0 }}
                  </span>
                  <span class="status-badge status-badge-danger">
                    删除 {{ selectedBundle.variable_manual?.summary?.deleted ?? 0 }}
                  </span>
                </div>
              </div>

              <div v-if="bundleManualRows.length === 0" class="text-[11px] text-ink-subtle">
                该版本相对环境基线无变量增删改差异。
              </div>
              <div v-else class="overflow-x-auto rounded border border-line bg-surface">
                <table class="w-full text-left text-[11px]">
                  <thead class="border-b border-line bg-surface-raised text-ink-muted">
                    <tr>
                      <th class="px-3 py-1.5">动作</th>
                      <th class="px-3 py-1.5">变量 Key</th>
                      <th class="px-3 py-1.5">类型 / 层级</th>
                      <th class="px-3 py-1.5">原值</th>
                      <th class="px-3 py-1.5">新值</th>
                    </tr>
                  </thead>
                  <tbody class="divide-y divide-line">
                    <tr v-for="(row, idx) in bundleManualRows" :key="`${row.key}-${idx}`">
                      <td class="px-3 py-1.5 font-semibold">{{ row.change_type }}</td>
                      <td class="tabular-mono px-3 py-1.5 font-semibold text-ink-strong">{{ row.key }}</td>
                      <td class="px-3 py-1.5 text-ink-muted">{{ row.var_type }} / {{ row.level }}</td>
                      <td class="tabular-mono px-3 py-1.5 text-ink-muted">{{ row.old_value ?? '—' }}</td>
                      <td class="tabular-mono px-3 py-1.5 text-ink">{{ row.new_value ?? '—' }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- ② 本次改造内容 -->
            <div class="rounded-card border border-line bg-surface-raised p-3.5">
              <div class="mb-2 flex items-center justify-between">
                <h4 class="text-xs font-bold text-ink-strong">② 本次改造内容</h4>
                <StatusBadge
                  :tone="qaDiffMeta(selectedBundle.change_content?.qa_diff_verdict).tone"
                  :label="qaDiffMeta(selectedBundle.change_content?.qa_diff_verdict).label"
                />
              </div>
              <p class="text-xs font-medium text-ink">{{ bundleChangeSummary }}</p>
              <pre v-if="bundleChangeDoc" class="code-block mt-2 max-h-40 text-[11px]">{{ bundleChangeDoc }}</pre>
            </div>

            <!-- ③ 对应程序版本包介质 -->
            <div class="rounded-card border border-line bg-surface-raised p-3.5">
              <div class="mb-2 flex items-center gap-1.5">
                <PackageCheck class="h-4 w-4 text-ink-brand" />
                <h4 class="text-xs font-bold text-ink-strong">③ 对应程序版本包介质与不可变 Digest</h4>
              </div>

              <div class="rounded border border-line bg-surface p-2.5 text-xs">
                <div class="font-semibold text-ink-strong">
                  容器镜像：{{
                    selectedBundle.artifact_media?.container_image?.image_ref
                      || (selectedBundle.image_name
                        ? `${selectedBundle.image_name}:${selectedBundle.image_tag || selectedBundle.version_ref || '未配置'}`
                        : '未配置')
                  }}
                </div>
                <div class="tabular-mono mt-1 break-all text-[11px] text-ink-muted">
                  SHA256 Digest: {{ selectedBundle.image_digest }}
                </div>
              </div>

              <div v-if="bundlePackageMedia.length > 0" class="mt-2 space-y-1.5">
                <div
                  v-for="(pkg, pIdx) in bundlePackageMedia"
                  :key="pIdx"
                  class="rounded border border-line bg-surface p-2 text-[11px]"
                >
                  <div class="font-semibold text-ink-strong">
                    {{ pkg.name }} {{ pkg.version ? `(${pkg.version})` : '' }}
                  </div>
                  <div v-if="pkg.sha256" class="tabular-mono text-ink-subtle">sha256: {{ pkg.sha256 }}</div>
                  <div v-if="pkg.url" class="tabular-mono text-ink-muted">{{ pkg.url }}</div>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </div>
  </div>
</template>
