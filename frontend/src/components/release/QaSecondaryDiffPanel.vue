<script setup lang="ts">
import { computed } from 'vue'
import { CircleAlert, CircleCheck, CircleX, FileDiff, Plus, ShieldCheck, Trash2 } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { BankEnv, ImageRecordItem } from '@/api/bankPlatform'
import type { CapabilitiesStatus } from '@/stores/capabilities'

export interface QaSecondaryDiffReportLike {
  app_id: number
  version_ref: string
  target_env: string
  verdict: 'PASS' | 'WARN' | 'BLOCK' | string
  summary: {
    doc_keys_count: number
    matched_count: number
    mismatched_count: number
    missing_in_platform_count: number
    undocumented_changes_count: number
    doc_conflicts_count: number
    cmdb_server_count: number
    offline_server_count: number
  }
  diffs: {
    matched: Array<Record<string, unknown>>
    mismatched: Array<Record<string, unknown>>
    missing_in_platform: Array<Record<string, unknown>>
    undocumented_changes: Array<Record<string, unknown>>
    doc_conflicts: Array<Record<string, unknown>>
  }
  cmdb_assets: {
    env: string
    bound_server_count: number
    servers: Array<Record<string, unknown>>
    offline_servers: Array<Record<string, unknown>>
  }
  checked_at: string
}

const props = defineProps<{
  diffForm: {
    version_ref: string
    target_env: BankEnv
    change_summary: string
    change_doc: string
    image_record_id: number | ''
  }
  packageMediaDraft: Array<{ name: string; version: string; url: string; sha256: string }>
  preprodImages: ImageRecordItem[]
  diffReport: QaSecondaryDiffReportLike | null
  runningDiff: boolean
  freezingBundle: boolean
  isSimulationRegistry: boolean
  capabilitiesStatus?: CapabilitiesStatus
  capabilitiesError?: string | null
  canMutateRelease: boolean
  canFreezeQaBundle: boolean
}>()

const emit = defineEmits<{
  (event: 'fillExample'): void
  (event: 'addMediaRow'): void
  (event: 'removeMediaRow', idx: number): void
  (event: 'runSecondaryDiff'): void
  (event: 'freezeBundle'): void
  (event: 'update:diffForm', next: typeof props.diffForm): void
}>()

function setDiffField<K extends keyof typeof props.diffForm>(key: K, value: (typeof props.diffForm)[K]): void {
  emit('update:diffForm', { ...props.diffForm, [key]: value })
}

const verdictUi = computed(() => {
  const v = props.diffReport?.verdict
  if (v === 'PASS')
    return { label: '比对通过 (PASS)', tone: 'success' as const, hero: 'verdict-hero-pass', icon: CircleCheck }
  if (v === 'WARN')
    return { label: '存在告警提示 (WARN)', tone: 'warning' as const, hero: 'verdict-hero-warn', icon: CircleAlert }
  if (v === 'BLOCK')
    return { label: '存在冲突/不一致阻断 (BLOCK)', tone: 'danger' as const, hero: 'verdict-hero-block', icon: CircleX }
  return { label: '未执行比对', tone: 'neutral' as const, hero: '', icon: CircleAlert }
})
</script>

<template>
  <div class="surface-card space-y-4 p-4">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
      <div>
        <div class="flex items-center gap-2">
          <h3 class="text-sm font-semibold text-ink-strong">变更文档提交与测试二次比对</h3>
          <StatusBadge
            v-if="capabilitiesStatus === 'error'"
            data-testid="capabilities-error-badge"
            tone="danger"
            label="能力未知/不可用"
          />
          <StatusBadge v-else-if="isSimulationRegistry" tone="warning" label="演练模式" />
        </div>
        <p v-if="capabilitiesStatus === 'error'" class="text-xs text-rose-700" role="alert">
          无法获取平台能力配置（{{ capabilitiesError || '接口异常' }}），已禁用示例填充动作。
        </p>
        <p class="text-xs text-ink-muted">
          直连平台分层变量库与 CMDB 绑定资产执行确定性核验，通过后由 QA 一键签核冻结发布包。
        </p>
      </div>
      <button
        v-if="capabilitiesStatus !== 'error' && isSimulationRegistry && canMutateRelease"
        type="button"
        data-testid="fill-example-diff-btn"
        class="btn btn-secondary btn-sm"
        @click="emit('fillExample')"
      >
        填入示例文档
      </button>
    </div>

    <div class="grid grid-cols-1 gap-3 md:grid-cols-4">
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">发布版本号 (version_ref) *</label>
        <input
          :value="diffForm.version_ref"
          type="text"
          data-testid="diff-version-ref-input"
          class="cyber-input w-full px-3 py-1.5 text-xs tabular-mono"
          placeholder="如 v2026.05.01"
          @input="setDiffField('version_ref', ($event.target as HTMLInputElement).value)"
        />
      </div>
      <div>
        <label class="mb-1 block text-xs font-medium text-ink-muted">比对目标环境</label>
        <select
          :value="diffForm.target_env"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          @change="setDiffField('target_env', ($event.target as HTMLSelectElement).value as BankEnv)"
        >
          <option value="preprod">preprod（模拟生产）</option>
          <option value="prod">prod（生产环境）</option>
          <option value="dev">dev（开发环境）</option>
        </select>
      </div>
      <div class="md:col-span-2">
        <label class="mb-1 block text-xs font-medium text-ink-muted">本次改造内容摘要</label>
        <input
          :value="diffForm.change_summary"
          type="text"
          class="cyber-input w-full px-3 py-1.5 text-xs"
          placeholder="概述本次功能改造、连接池/参数调整要点"
          @input="setDiffField('change_summary', ($event.target as HTMLInputElement).value)"
        />
      </div>
    </div>

    <div>
      <label class="mb-1 block text-xs font-medium text-ink-muted">变更参数声明文档 (Key=Value / 变更清单)</label>
      <textarea
        :value="diffForm.change_doc"
        rows="5"
        data-testid="diff-change-doc-input"
        class="cyber-input w-full px-3 py-2 font-mono text-xs"
        placeholder="每行声明一个变量变更，例如：&#10;JVM_XMX=2048m&#10;DB_POOL_MAX=100"
        @input="setDiffField('change_doc', ($event.target as HTMLTextAreaElement).value)"
      ></textarea>
    </div>

    <div class="rounded-card border border-line bg-surface-raised p-3">
      <div class="mb-2 flex items-center justify-between gap-2">
        <span class="text-xs font-semibold text-ink-strong">非 PaaS 程序版本包介质（可选）</span>
        <button v-if="canMutateRelease" type="button" class="btn btn-secondary btn-sm" @click="emit('addMediaRow')">
          <Plus class="h-3 w-3" />
          <span>添加程序介质</span>
        </button>
      </div>
      <div v-if="packageMediaDraft.length === 0" class="text-[11px] text-ink-subtle">
        若本次包含传统虚机程序包或数据库脚本介质，可点击添加并登记 SHA256 校验值。
      </div>
      <div v-for="(item, idx) in packageMediaDraft" :key="idx" class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-12">
        <input
          v-model="item.name"
          type="text"
          placeholder="包名称如 core-batch.tar.gz"
          class="cyber-input px-2.5 py-1 text-xs sm:col-span-3"
          :disabled="!canMutateRelease"
        />
        <input
          v-model="item.version"
          type="text"
          placeholder="版本"
          class="cyber-input px-2.5 py-1 text-xs sm:col-span-2"
          :disabled="!canMutateRelease"
        />
        <input
          v-model="item.url"
          type="text"
          placeholder="制品库或 NAS 路径"
          class="cyber-input px-2.5 py-1 text-xs sm:col-span-3"
          :disabled="!canMutateRelease"
        />
        <input
          v-model="item.sha256"
          type="text"
          placeholder="64位 SHA256"
          class="cyber-input px-2.5 py-1 text-xs tabular-mono sm:col-span-3"
          :disabled="!canMutateRelease"
        />
        <button
          v-if="canMutateRelease"
          type="button"
          class="btn btn-ghost btn-sm text-status-danger sm:col-span-1"
          @click="emit('removeMediaRow', idx)"
        >
          <Trash2 class="h-3.5 w-3.5" />
        </button>
      </div>
    </div>

    <div v-if="canMutateRelease" class="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-3">
      <button
        type="button"
        data-testid="run-secondary-diff-btn"
        class="btn btn-primary"
        :disabled="runningDiff"
        @click="emit('runSecondaryDiff')"
      >
        <FileDiff class="h-4 w-4" />
        <span>{{ runningDiff ? '比对中...' : '运行测试文档二次比对' }}</span>
      </button>

      <div v-if="canFreezeQaBundle" class="flex flex-wrap items-center gap-2">
        <select
          :value="diffForm.image_record_id"
          aria-label="选择准生产镜像"
          class="cyber-input px-3 py-1.5 text-xs"
          @change="
            setDiffField(
              'image_record_id',
              ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : '',
            )
          "
        >
          <option value="">选择待冻结的 preprod 镜像</option>
          <option v-for="img in preprodImages" :key="img.id" :value="img.id">
            #{{ img.id }} {{ img.image_name }}:{{ img.image_tag }} ({{ img.image_digest.slice(0, 18) }}...)
          </option>
        </select>
        <button
          type="button"
          data-testid="freeze-bundle-btn"
          class="btn btn-secondary"
          :disabled="freezingBundle || diffReport?.verdict === 'BLOCK'"
          @click="emit('freezeBundle')"
        >
          <ShieldCheck class="h-4 w-4" />
          <span>{{ freezingBundle ? '签核冻结中...' : '一键签核冻结发布包' }}</span>
        </button>
      </div>
    </div>
    <div v-else class="border-t border-line pt-3 text-xs text-ink-subtle">
      当前账号为只读视角，仅可查看测试比对结果与冻结发布包信息。
    </div>
  </div>

  <div v-if="diffReport" class="space-y-4">
    <div class="verdict-hero" :class="verdictUi.hero">
      <div class="verdict-icon">
        <component :is="verdictUi.icon" class="h-5 w-5" />
      </div>
      <div class="min-w-0 flex-1">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-base font-bold text-ink-strong">{{ verdictUi.label }}</span>
          <StatusBadge :tone="verdictUi.tone" :label="diffReport.verdict" />
          <span class="env-pill" :class="`env-pill-${diffReport.target_env}`">
            {{ diffReport.target_env.toUpperCase() }}
          </span>
        </div>
        <p class="mt-1 text-xs text-ink-muted">
          文档参数 {{ diffReport.summary.doc_keys_count }} 项 · 一致 {{ diffReport.summary.matched_count }} · 不一致
          {{ diffReport.summary.mismatched_count }} · 平台缺失 {{ diffReport.summary.missing_in_platform_count }} ·
          版本未声明变更 {{ diffReport.summary.undocumented_changes_count }} · CMDB 绑定节点
          {{ diffReport.summary.cmdb_server_count }} 台（离线 {{ diffReport.summary.offline_server_count }} 台）
        </p>
      </div>
    </div>

    <div class="table-shell">
      <div class="border-b border-line bg-surface-raised px-4 py-2.5 text-xs font-semibold text-ink-strong">
        平台变量库与 CMDB 差异明细
      </div>
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2">状态</th>
              <th class="px-4 py-2">变量 Key</th>
              <th class="px-4 py-2">文档声明值</th>
              <th class="px-4 py-2">平台生效值</th>
              <th class="px-4 py-2">说明</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-for="(item, i) in diffReport.diffs.mismatched" :key="`mis-${i}`" class="bg-rose-500/5">
              <td class="px-4 py-2"><StatusBadge tone="danger" label="不一致" /></td>
              <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.actual_value }}</td>
              <td class="px-4 py-2 text-status-danger">{{ item.reason }}</td>
            </tr>
            <tr v-for="(item, i) in diffReport.diffs.missing_in_platform" :key="`miss-${i}`" class="bg-rose-500/5">
              <td class="px-4 py-2"><StatusBadge tone="danger" label="平台缺失" /></td>
              <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
              <td class="px-4 py-2 text-ink-subtle">—</td>
              <td class="px-4 py-2 text-status-danger">{{ item.reason }}</td>
            </tr>
            <tr v-for="(item, i) in diffReport.diffs.doc_conflicts" :key="`conf-${i}`" class="bg-rose-500/5">
              <td class="px-4 py-2"><StatusBadge tone="danger" label="文档冲突" /></td>
              <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.first ?? '—' }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.second ?? '—' }}</td>
              <td class="px-4 py-2 text-status-danger">文档内同一变量存在冲突声明</td>
            </tr>
            <tr v-for="(item, i) in diffReport.diffs.undocumented_changes" :key="`undoc-${i}`" class="bg-amber-500/5">
              <td class="px-4 py-2"><StatusBadge tone="warning" label="文档漏记" /></td>
              <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
              <td class="px-4 py-2 text-ink-subtle">未声明</td>
              <td class="tabular-mono px-4 py-2">{{ item.new_value ?? '—' }}</td>
              <td class="px-4 py-2 text-status-warning">{{ item.reason }}</td>
            </tr>
            <tr v-for="(item, i) in diffReport.diffs.matched" :key="`ok-${i}`">
              <td class="px-4 py-2"><StatusBadge tone="success" label="一致" /></td>
              <td class="tabular-mono px-4 py-2 font-semibold">{{ item.key }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.doc_value }}</td>
              <td class="tabular-mono px-4 py-2">{{ item.actual_value }}</td>
              <td class="px-4 py-2 text-ink-subtle">来源层级: {{ item.source_layer }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
