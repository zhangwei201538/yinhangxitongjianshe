<script setup lang="ts">
import { Server, Terminal } from '@lucide/vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { BankEnv, BoundServerItem } from '@/api/bankPlatform'
import type { BankEnvScope } from '@/stores/appContext'
import { statusLabel } from '@/utils/display'

defineProps<{
  servers: BoundServerItem[]
  filteredServers: BoundServerItem[]
  serverEnvFilter: BankEnvScope
  canManageAppProfile: boolean
  isOperator: boolean
}>()

const emit = defineEmits<{
  (event: 'update:serverEnvFilter', value: BankEnvScope): void
  (event: 'bindServers'): void
  (event: 'jumpObservability', server: BoundServerItem): void
  (event: 'jumpSsh', server: BoundServerItem): void
}>()

function serverStatusTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'online') return 'success'
  if (status === 'warning') return 'warning'
  if (status === 'critical' || status === 'offline') return 'danger'
  return 'neutral'
}
</script>

<template>
  <div class="table-shell">
    <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-raised px-4 py-2.5">
      <div class="flex items-center gap-2">
        <Server class="h-4 w-4 text-ink-brand" />
        <h3 class="text-sm font-semibold text-ink-strong">关联 CMDB 服务器清单</h3>
      </div>
      <div class="flex flex-wrap items-center gap-1.5">
        <button
          v-if="canManageAppProfile"
          type="button"
          data-testid="bind-app-servers-btn"
          class="btn btn-secondary btn-sm mr-2"
          @click="emit('bindServers')"
        >
          绑定/调整节点
        </button>
        <button
          type="button"
          class="rounded-control border px-2.5 py-1 text-[11px] font-medium"
          :class="
            serverEnvFilter === 'all'
              ? 'border-brand-600 bg-brand-600 text-white'
              : 'border-line bg-surface text-ink-muted'
          "
          @click="emit('update:serverEnvFilter', 'all')"
        >
          全部 ({{ servers.length }})
        </button>
        <button
          v-for="envKey in ['dev', 'preprod', 'prod'] as BankEnv[]"
          :key="envKey"
          type="button"
          class="env-pill cursor-pointer"
          :class="
            serverEnvFilter === envKey
              ? `env-pill-${envKey} ring-1 ring-current`
              : 'border-line bg-surface text-ink-subtle'
          "
          @click="emit('update:serverEnvFilter', envKey)"
        >
          {{ envKey.toUpperCase() }}
        </button>
      </div>
    </div>

    <div class="overflow-x-auto">
      <table class="w-full text-left text-xs">
        <thead class="border-b border-line bg-surface-raised text-[11px] text-ink-muted">
          <tr>
            <th class="px-4 py-2.5 font-semibold">主机名 / IP:端口</th>
            <th class="px-4 py-2.5 font-semibold">环境 / PaaS 分组</th>
            <th class="px-4 py-2.5 font-semibold">状态</th>
            <th class="px-4 py-2.5 font-semibold">CPU / 内存 / 磁盘</th>
            <th class="px-4 py-2.5 text-right font-semibold">操作</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr v-if="filteredServers.length === 0">
            <td colspan="5" class="px-4 py-8 text-center text-ink-subtle">
              当前应用暂无绑定的 CMDB 服务器节点
            </td>
          </tr>
          <tr v-for="srv in filteredServers" :key="srv.binding_id" class="hover:bg-surface-hover/60">
            <td class="px-4 py-2.5">
              <div class="font-semibold text-ink-strong">{{ srv.hostname }}</div>
              <div class="tabular-mono text-[11px] text-ink-subtle">{{ srv.ip }}:{{ srv.port }}</div>
            </td>
            <td class="px-4 py-2.5">
              <div class="flex items-center gap-1.5">
                <span class="env-pill" :class="`env-pill-${srv.env}`">{{ srv.env.toUpperCase() }}</span>
                <span class="rounded border border-line bg-surface-raised px-1.5 py-0.5 text-[11px] text-ink-muted">
                  {{ srv.role_label || srv.group_name || '通用节点' }}
                </span>
              </div>
            </td>
            <td class="px-4 py-2.5">
              <StatusBadge :tone="serverStatusTone(srv.status)" :label="statusLabel(srv.status)" />
            </td>
            <td class="tabular-mono px-4 py-2.5 text-[11px] text-ink-muted">
              CPU {{ srv.cpu_usage }}% · MEM {{ srv.mem_usage }}% · DSK {{ srv.disk_usage }}%
            </td>
            <td class="space-x-1.5 whitespace-nowrap px-4 py-2.5 text-right">
              <button type="button" class="btn btn-secondary btn-sm" @click="emit('jumpObservability', srv)">
                监控
              </button>
              <button
                v-if="isOperator"
                type="button"
                class="btn btn-secondary btn-sm"
                @click="emit('jumpSsh', srv)"
              >
                <Terminal class="h-3 w-3" />
                <span>Web SSH</span>
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
