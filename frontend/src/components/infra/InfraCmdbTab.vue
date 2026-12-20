<script setup lang="ts">
import type { InfraCluster, InfraHost, InfraOverview } from '@/api/infraOps'
import { fmtInfraTime, HOST_STATUS, KEY_STATE, TOFU_LABEL } from '@/utils/infraFormat'

defineProps<{
  overview: InfraOverview | null
  activeCluster: InfraCluster | null
  hosts: InfraHost[]
  filteredHosts: InfraHost[]
  idcOptions: string[]
  envOptions: string[]
  canWrite: boolean
  isAdmin: boolean
  loading: boolean
  busy: string
  clusterNameById: (id: number) => string
}>()

const hostFilters = defineModel<{ q: string; idc: string; env: string; status: string }>('hostFilters', {
  required: true,
})

const emit = defineEmits<{
  inspect: [host: InfraHost]
  edit: [host: InfraHost]
  remove: [host: InfraHost]
}>()
</script>

<template>
  <dl class="bank-overview" aria-label="基础设施概览">
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">纳管主机</dt>
      <dd class="bank-ov-v">{{ overview?.hosts_total ?? 0 }}<em>台</em></dd>
      <span class="bank-ov-sub">{{ activeCluster ? activeCluster.code : '全部集群' }}</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">在线主机</dt>
      <dd class="bank-ov-v is-ok">{{ overview?.hosts_online ?? 0 }}<em>台</em></dd>
      <span class="bank-ov-sub"
        >降级 {{ overview?.hosts_degraded ?? 0 }} · 离线 {{ overview?.hosts_offline ?? 0 }}</span
      >
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">SSH 指纹异常</dt>
      <dd class="bank-ov-v" :class="(overview?.key_alerts ?? 0) > 0 ? 'is-bad' : 'is-ok'">
        {{ overview?.key_alerts ?? 0 }}<em>项</em>
      </dd>
      <span class="bank-ov-sub">待确认 / 已过期密钥</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">生效网关路由</dt>
      <dd class="bank-ov-v">{{ overview?.gateway_routes ?? 0 }}<em>条</em></dd>
      <span class="bank-ov-sub">网络策略 {{ overview?.network_policies ?? 0 }} 条</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">中间件参数</dt>
      <dd class="bank-ov-v">{{ overview?.middleware_params ?? 0 }}<em>项</em></dd>
      <span class="bank-ov-sub">跨组件集中配置</span>
    </div>
    <div class="bank-ov-cell">
      <dt class="bank-ov-k">灾备演练</dt>
      <dd class="bank-ov-v">
        {{ overview?.drills_completed ?? 0 }}<em>/ {{ overview?.drills_total ?? 0 }}</em>
      </dd>
      <span class="bank-ov-sub">已完成切换演练</span>
    </div>
  </dl>

  <section class="bank-card">
    <div class="bank-card-head">
      <h2>主机资产清单</h2>
      <span class="bank-card-meta">匹配 {{ filteredHosts.length }} 台 / 共 {{ hosts.length }} 台</span>
    </div>
    <div class="bank-toolbar">
      <input
        v-model="hostFilters.q"
        type="search"
        class="bank-input bank-grow"
        placeholder="搜索主机名 / IP / 角色"
        aria-label="搜索主机"
      />
      <select v-model="hostFilters.idc" class="bank-select" aria-label="机房筛选">
        <option value="">全部机房</option>
        <option v-for="idc in idcOptions" :key="idc" :value="idc">{{ idc }}</option>
      </select>
      <select v-model="hostFilters.env" class="bank-select" aria-label="环境筛选">
        <option value="">全部环境</option>
        <option v-for="env in envOptions" :key="env" :value="env">{{ env }}</option>
      </select>
      <select v-model="hostFilters.status" class="bank-select" aria-label="状态筛选">
        <option value="">全部状态</option>
        <option value="online">在线</option>
        <option value="degraded">降级</option>
        <option value="offline">离线</option>
      </select>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>主机 / 角色</th>
            <th>管理地址</th>
            <th>环境 / 机房</th>
            <th>规格 / OS</th>
            <th>SSH 指纹</th>
            <th>状态</th>
            <th>最近巡检</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="host in filteredHosts" :key="host.id">
            <td>
              <span class="bank-cell-main">{{ host.hostname }}</span>
              <span class="bank-cell-sub">{{ host.role }} · {{ clusterNameById(host.cluster_id) }}</span>
            </td>
            <td>
              <span class="bank-mono">{{ host.ssh_user }}@{{ host.ip }}:{{ host.port }}</span
              ><span class="bank-cell-sub"
                >连接超时 {{ host.conn_timeout }}s · {{ TOFU_LABEL[host.tofu_policy] || host.tofu_policy }}</span
              >
            </td>
            <td>
              {{ host.env }}<span class="bank-cell-sub">{{ host.idc }}</span>
            </td>
            <td>
              {{ host.spec || '—' }}<span class="bank-cell-sub">{{ host.os_info || '—' }}</span>
            </td>
            <td>
              <span class="bank-badge" :class="`is-${KEY_STATE[host.key_state]?.tone || 'neutral'}`">{{
                KEY_STATE[host.key_state]?.label || host.key_state
              }}</span>
              <span class="bank-cell-sub bank-mono" :title="host.fingerprint">{{
                host.fingerprint ? host.fingerprint.slice(0, 16) + '…' : '—'
              }}</span>
            </td>
            <td>
              <span class="bank-badge" :class="`is-${HOST_STATUS[host.status]?.tone || 'neutral'}`"
                ><i class="bank-dot"></i>{{ HOST_STATUS[host.status]?.label || host.status }}</span
              >
              <span class="bank-cell-sub">{{ host.latency_ms !== null ? `${host.latency_ms} ms` : '无响应' }}</span>
            </td>
            <td class="is-nowrap">
              {{ fmtInfraTime(host.last_inspected_at)
              }}<span class="bank-cell-sub">CPU {{ host.cpu_usage ?? '—' }}% · MEM {{ host.mem_usage ?? '—' }}%</span>
            </td>
            <td>
              <div class="bank-actions-cell">
                <button
                  v-if="canWrite"
                  type="button"
                  class="bank-btn is-sm"
                  :disabled="busy === `inspect-${host.id}`"
                  @click="emit('inspect', host)"
                >
                  {{ busy === `inspect-${host.id}` ? '巡检中…' : '巡检' }}
                </button>
                <button v-if="canWrite" type="button" class="bank-btn is-sm" @click="emit('edit', host)">编辑</button>
                <button v-if="isAdmin" type="button" class="bank-btn is-sm is-danger" @click="emit('remove', host)">
                  移除
                </button>
              </div>
            </td>
          </tr>
          <tr v-if="!filteredHosts.length">
            <td colspan="8">
              <div class="bank-empty">
                {{ loading ? '正在加载主机台账…' : '当前筛选条件下暂无主机，可通过「新增主机」纳管资产。' }}
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
