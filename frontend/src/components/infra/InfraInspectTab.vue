<script setup lang="ts">
import type { HostInspection, InfraHost } from '@/api/infraOps'
import { fmtInfraTime, HOST_STATUS, INSPECTION_STATUS } from '@/utils/infraFormat'

defineProps<{
  clusterName: string
  hosts: InfraHost[]
  inspections: HostInspection[]
  canWrite: boolean
  loading: boolean
  busy: string
}>()

const emit = defineEmits<{
  inspect: [host: InfraHost]
}>()
</script>

<template>
  <section class="bank-card">
    <div class="bank-card-head">
      <h2>主机巡检操作台</h2>
      <span class="bank-card-meta">{{ clusterName }} · 共 {{ hosts.length }} 台</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>主机</th>
            <th>地址</th>
            <th>状态</th>
            <th>最近巡检时间</th>
            <th>最近结果</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="host in hosts" :key="host.id">
            <td>
              <span class="bank-cell-main">{{ host.hostname }}</span><span class="bank-cell-sub"
                >{{ host.role }} · {{ host.env }}</span
              >
            </td>
            <td class="bank-mono">{{ host.ip }}:{{ host.port }}</td>
            <td>
              <span class="bank-badge" :class="`is-${HOST_STATUS[host.status]?.tone || 'neutral'}`">{{
                HOST_STATUS[host.status]?.label || host.status
              }}</span>
            </td>
            <td class="is-nowrap">{{ fmtInfraTime(host.last_inspected_at) }}</td>
            <td>
              <template v-if="inspections.find((i) => i.host_id === host.id)">
                <span
                  class="bank-badge"
                  :class="`is-${INSPECTION_STATUS[inspections.find((i) => i.host_id === host.id)!.status]?.tone || 'neutral'}`"
                  >{{ INSPECTION_STATUS[inspections.find((i) => i.host_id === host.id)!.status]?.label }}</span
                >
              </template>
              <span v-else class="bank-muted">尚无巡检记录</span>
            </td>
            <td>
              <button
                v-if="canWrite"
                type="button"
                class="bank-btn is-sm"
                :disabled="busy === `inspect-${host.id}`"
                @click="emit('inspect', host)"
              >
                {{ busy === `inspect-${host.id}` ? '巡检中…' : '立即巡检' }}</button><span v-else class="bank-muted"
                >只读</span
              >
            </td>
          </tr>
          <tr v-if="!hosts.length">
            <td colspan="6">
              <div class="bank-empty">{{ loading ? '加载中…' : '当前集群暂无主机。' }}</div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class="bank-card">
    <div class="bank-card-head">
      <h2>巡检记录</h2>
      <span class="bank-card-meta">最近 {{ inspections.length }} 条 · 巡检人 / 时间 / 指标 / 问题项</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>巡检时间</th>
            <th>主机</th>
            <th>结果</th>
            <th>巡检摘要</th>
            <th>CPU / 内存 / 磁盘</th>
            <th>巡检人</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in inspections" :key="row.id">
            <td class="is-nowrap">{{ fmtInfraTime(row.inspected_at) }}</td>
            <td>
              <span class="bank-cell-main">{{ row.hostname }}</span>
            </td>
            <td>
              <span class="bank-badge" :class="`is-${INSPECTION_STATUS[row.status]?.tone || 'neutral'}`">{{
                INSPECTION_STATUS[row.status]?.label || row.status
              }}</span>
            </td>
            <td>
              <span>{{ row.summary }}</span>
              <span v-if="row.issues.length" class="bank-cell-sub">问题项：{{ row.issues.join('；') }}</span>
            </td>
            <td class="bank-mono is-nowrap">
              {{ row.metrics.cpu_usage ?? '—' }}% / {{ row.metrics.mem_usage ?? '—' }}% /
              {{ row.metrics.disk_usage ?? '—' }}%
            </td>
            <td>{{ row.inspected_by }}</td>
          </tr>
          <tr v-if="!inspections.length">
            <td colspan="6">
              <div class="bank-empty">
                暂无巡检记录。{{ canWrite ? '点击上方「同步探活全集群」或单台「立即巡检」生成结果。' : '' }}
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
