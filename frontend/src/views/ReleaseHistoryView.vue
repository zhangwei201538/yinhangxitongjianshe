<script setup lang="ts">
import { ref } from 'vue'
import ReleaseAuditResult from '@/components/ReleaseAuditResult.vue'
import PageHeader from '@/components/PageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { api } from '@/api/client'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'
import type { ReleaseRun, ReleaseRunSummary } from '@/api/releaseTypes'

const ui = useUiStore()
const runs = ref<ReleaseRunSummary[]>([])
const total = ref(0)
const selected = ref<ReleaseRun | null>(null)
const loading = ref(false)
const detailLoadingId = ref<number | null>(null)

function verdictTone(verdict: string): 'success' | 'warning' | 'danger' {
  if (verdict === 'PASS') return 'success'
  if (verdict === 'BLOCK') return 'danger'
  return 'warning'
}

function verdictLabel(verdict: string): string {
  if (verdict === 'PASS') return '通过'
  if (verdict === 'BLOCK') return '阻断'
  return '暂缓'
}

async function loadRuns(): Promise<void> {
  loading.value = true
  try {
    const data = await api.get<{ items: ReleaseRunSummary[]; total: number }>('/release-audit/audits?limit=100')
    runs.value = data.items
    total.value = data.total
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    loading.value = false
  }
}

async function viewRun(id: number): Promise<void> {
  if (detailLoadingId.value !== null) return
  detailLoadingId.value = id
  try {
    const data = await api.get<{ run: ReleaseRun }>(`/release-audit/audits/${id}`)
    selected.value = data.run
    document.getElementById('release-audit-detail')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } catch (error) {
    ui.notify((error as Error).message, 'error')
  } finally {
    detailLoadingId.value = null
  }
}

void loadRuns()
</script>

<template>
  <section class="page-shell">
    <PageHeader
      title="审核记录"
      description="查看历史发布审核结论、Diff 明细、Agent Trace 与完整报告，支持按相同服务重新发起审核。"
    >
      <template #actions>
        <button type="button" class="btn btn-secondary" :disabled="loading" @click="loadRuns">
          {{ loading ? '刷新中...' : '刷新记录' }}
        </button>
      </template>
    </PageHeader>

    <div class="table-shell">
      <div class="border-b border-brand-500/20 px-4 py-3 text-xs text-slate-400">
        显示最近 {{ runs.length }} 条 / 共 {{ total }} 条审核记录
      </div>
      <table class="w-full text-left text-xs">
        <thead class="border-b border-brand-500/20 bg-slate-900/50 text-slate-400">
          <tr>
            <th class="px-4 py-3">ID</th>
            <th class="px-4 py-3">应用 / 投产日期</th>
            <th class="px-4 py-3">结论</th>
            <th class="px-4 py-3">摘要</th>
            <th class="px-4 py-3">审核人</th>
            <th class="px-4 py-3">时间</th>
            <th class="px-4 py-3">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-slate-800/70">
          <tr v-if="runs.length === 0">
            <td colspan="7" class="px-4 py-10 text-center text-slate-400">{{ loading ? '加载中...' : '暂无审核记录' }}</td>
          </tr>
          <tr v-for="item in runs" :key="item.id" class="hover:bg-brand-500/5">
            <td class="px-4 py-2.5 font-mono text-slate-400">#{{ item.id }}</td>
            <td class="px-4 py-2.5">
              <div class="font-medium text-brand-200">{{ item.service_name }}</div>
              <div class="mt-0.5 font-mono text-[11px] text-slate-500">{{ item.release_date || '未指定日期' }}</div>
            </td>
            <td class="px-4 py-2.5"><StatusBadge :tone="verdictTone(item.verdict)" :label="`${verdictLabel(item.verdict)} · ${item.verdict}`" /></td>
            <td class="max-w-lg break-words px-4 py-2.5 text-slate-300">{{ item.summary }}</td>
            <td class="px-4 py-2.5 text-slate-300">{{ item.created_by }}</td>
            <td class="whitespace-nowrap px-4 py-2.5 font-mono text-slate-400">{{ fmtTime(item.created_at) }}</td>
            <td class="px-4 py-2.5">
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="detailLoadingId === item.id"
                @click="viewRun(item.id)"
              >
                {{ detailLoadingId === item.id ? '加载中...' : '查看详情' }}
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <div v-if="selected" id="release-audit-detail" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="text-sm font-semibold text-brand-200">审核详情 #{{ selected.id }} · {{ selected.service_name }}</h3>
        <RouterLink
          :to="{ path: '/release-audit/audit', query: { service: selected.service_name, ...(selected.pipeline_id ? { pipeline: String(selected.pipeline_id) } : {}) } }"
          class="btn btn-secondary btn-sm"
        >
          以相同服务重新审核
        </RouterLink>
      </div>
      <ReleaseAuditResult :run="selected" />
    </div>
  </section>
</template>
