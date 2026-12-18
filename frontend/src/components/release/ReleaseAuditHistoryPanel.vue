<script setup lang="ts">
import { ref } from 'vue'
import ReleaseAuditResult from '@/components/ReleaseAuditResult.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { api } from '@/api/client'
import type { ReleaseRun, ReleaseRunSummary } from '@/api/releaseTypes'
import { useUiStore } from '@/stores/ui'
import { fmtTime } from '@/utils/time'

const emit = defineEmits<{
  (event: 'reaudit', payload: { service: string; pipeline?: string }): void
}>()

const ui = useUiStore()
const runs = ref<ReleaseRunSummary[]>([])
const total = ref(0)
const selected = ref<ReleaseRun | null>(null)
const loading = ref(false)
const detailLoadingId = ref<number | null>(null)

function verdictTone(verdict: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (verdict === 'PASS') return 'success'
  if (verdict === 'BLOCK') return 'danger'
  if (verdict === 'WARN') return 'warning'
  return 'neutral'
}

function verdictLabel(verdict: string): string {
  if (verdict === 'PASS') return '通过'
  if (verdict === 'BLOCK') return '阻断'
  if (verdict === 'WARN') return '暂缓'
  return '未执行'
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
  <div class="space-y-4">
    <div class="table-shell">
      <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
        <span class="text-xs font-medium text-ink-muted"
          >显示最近 {{ runs.length }} 条 / 共 {{ total }} 条 AI 审核记录</span
        >
        <button type="button" class="btn btn-secondary btn-sm" :disabled="loading" @click="loadRuns">
          {{ loading ? '刷新中...' : '刷新记录' }}
        </button>
      </div>
      <div class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
            <tr>
              <th class="px-4 py-2.5">ID</th>
              <th class="px-4 py-2.5">应用 / 投产日期</th>
              <th class="px-4 py-2.5">结论</th>
              <th class="px-4 py-2.5">摘要</th>
              <th class="px-4 py-2.5">审核人</th>
              <th class="px-4 py-2.5">时间</th>
              <th class="px-4 py-2.5">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-if="runs.length === 0">
              <td colspan="7" class="px-4 py-8 text-center text-ink-subtle">
                {{ loading ? '加载中...' : '暂无审核记录' }}
              </td>
            </tr>
            <tr v-for="item in runs" :key="item.id" class="hover:bg-surface-hover/60">
              <td class="tabular-mono px-4 py-2.5 text-ink-subtle">#{{ item.id }}</td>
              <td class="px-4 py-2.5">
                <div class="font-medium text-ink-strong">{{ item.service_name }}</div>
                <div class="tabular-mono mt-0.5 text-[11px] text-ink-subtle">
                  {{ item.release_date || '未指定日期' }}
                </div>
              </td>
              <td class="px-4 py-2.5">
                <StatusBadge
                  :tone="verdictTone(item.verdict)"
                  :label="`${verdictLabel(item.verdict)} · ${item.verdict || '未执行'}`"
                />
              </td>
              <td class="max-w-lg break-words px-4 py-2.5 text-ink">{{ item.summary }}</td>
              <td class="px-4 py-2.5 text-ink-muted">{{ item.created_by }}</td>
              <td class="tabular-mono whitespace-nowrap px-4 py-2.5 text-ink-subtle">{{ fmtTime(item.created_at) }}</td>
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
    </div>

    <div v-if="selected" id="release-audit-detail" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="text-sm font-semibold text-ink-strong">审核详情 #{{ selected.id }} · {{ selected.service_name }}</h3>
        <button
          type="button"
          class="btn btn-secondary btn-sm"
          @click="
            emit('reaudit', {
              service: selected.service_name,
              pipeline: selected.pipeline_id ? String(selected.pipeline_id) : undefined,
            })
          "
        >
          以相同服务重新审核
        </button>
      </div>
      <ReleaseAuditResult :run="selected" />
    </div>
  </div>
</template>
