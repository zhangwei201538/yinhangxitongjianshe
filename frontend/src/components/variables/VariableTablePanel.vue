<script setup lang="ts">
import { Edit3, Lock, Trash2 } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { AppVariableItem, VariableScopeType } from '@/api/bankPlatform'

defineProps<{
  scopeType: VariableScopeType
  currentScopeRef: string
  variables: AppVariableItem[]
  loading: boolean
  canMutateScope: boolean
}>()

const emit = defineEmits<{
  (event: 'edit', item: AppVariableItem): void
  (event: 'delete', item: AppVariableItem): void
}>()

function varTypeLabel(vt: string): string {
  if (vt === 'dynamic') return '动态变量'
  if (vt === 'paas') return 'PaaS 变量'
  if (vt === 'non_paas') return '非 PaaS 变量'
  return vt
}

function varTypeTone(vt: string): 'info' | 'success' | 'warning' | 'neutral' {
  if (vt === 'dynamic') return 'info'
  if (vt === 'paas') return 'success'
  if (vt === 'non_paas') return 'warning'
  return 'neutral'
}
</script>

<template>
  <div class="table-shell xl:col-span-7">
    <div class="flex items-center justify-between border-b border-line bg-surface-raised px-4 py-2.5">
      <div>
        <h3 class="text-xs font-semibold text-ink-strong">
          分层变量清单 ·
          <span class="tabular-mono text-ink-brand">{{ scopeType }}:{{ currentScopeRef }}</span>
        </h3>
        <p class="text-[11px] text-ink-subtle">敏感变量统一脱敏为 ***MASKED***，导出/导入均保持加密态</p>
      </div>
      <span class="tabular-mono text-[11px] text-ink-subtle">共 {{ variables.length }} 项</span>
    </div>

    <div class="overflow-x-auto">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
          <tr>
            <th class="px-3 py-2 font-semibold">变量 Key / 分组</th>
            <th class="px-3 py-2 font-semibold">变量值</th>
            <th class="px-3 py-2 font-semibold">类型 / 层级</th>
            <th class="px-3 py-2 font-semibold">更新信息</th>
            <th class="px-3 py-2 text-right font-semibold">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr v-if="loading && variables.length === 0">
            <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">正在加载分层变量...</td>
          </tr>
          <tr v-else-if="variables.length === 0">
            <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">
              <template v-if="canMutateScope">
                当前筛选条件下暂无变量定义，可点击「新增变量」或通过 Excel 批量导入。
              </template>
              <template v-else>
                当前筛选条件下暂无变量定义（只读视角）。
              </template>
            </td>
          </tr>
          <tr v-for="item in variables" :key="item.id" class="hover:bg-surface-hover/60">
            <td class="px-3 py-2.5">
              <div class="flex items-center gap-1.5">
                <Lock v-if="item.is_secret" class="h-3 w-3 shrink-0 text-status-warning" />
                <span class="tabular-mono font-semibold text-ink-strong">{{ item.key }}</span>
              </div>
              <div v-if="item.paas_group || item.description" class="mt-0.5 text-[11px] text-ink-subtle">
                <span v-if="item.paas_group" class="code-inline mr-1">{{ item.paas_group }}</span>
                <span>{{ item.description }}</span>
              </div>
            </td>
            <td class="max-w-[200px] px-3 py-2.5">
              <code
                class="tabular-mono break-all rounded px-1.5 py-0.5 text-[11px]"
                :class="item.is_secret ? 'bg-amber-500/10 text-status-warning' : 'bg-surface-raised text-ink'"
              >
                {{ item.value }}
              </code>
            </td>
            <td class="px-3 py-2.5">
              <div class="flex flex-wrap items-center gap-1">
                <StatusBadge :tone="varTypeTone(item.var_type)" :label="varTypeLabel(item.var_type)" />
                <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                  {{ item.level === 'node' ? `节点级 #${item.target_node_id}` : '公共级' }}
                </span>
              </div>
            </td>
            <td class="px-3 py-2.5 text-[11px] text-ink-muted">
              <div>{{ item.updated_by || '—' }}</div>
            </td>
            <td class="whitespace-nowrap px-3 py-2.5 text-right">
              <template v-if="canMutateScope">
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  title="编辑变量"
                  @click="emit('edit', item)"
                >
                  <Edit3 class="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm text-status-danger"
                  title="删除变量"
                  @click="emit('delete', item)"
                >
                  <Trash2 class="h-3.5 w-3.5" />
                </button>
              </template>
              <span v-else class="text-[11px] text-ink-subtle">只读</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
