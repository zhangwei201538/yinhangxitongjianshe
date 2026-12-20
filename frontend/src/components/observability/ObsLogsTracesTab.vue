<script setup lang="ts">
import type { ObsLogEntry, ObsTraceSummary } from '@/api/obsCollab'
import { fmtObsMs, fmtObsTime, LEVEL_TONE } from '@/utils/obsFormat'

defineProps<{
  logs: ObsLogEntry[]
  traces: ObsTraceSummary[]
  knownServices: string[]
  busy: string
}>()

const logFilters = defineModel<{ service: string; level: string; keyword: string; trace_id: string }>('logFilters', {
  required: true,
})
const traceFilters = defineModel<{ service: string; status: string }>('traceFilters', { required: true })

const emit = defineEmits<{
  applyLogFilters: []
  resetLogFilters: []
  applyTraceFilters: []
  filterByTrace: [traceId: string]
  openTrace: [traceId: string]
}>()
</script>

<template>
  <section class="bank-card">
    <div class="bank-card-head">
      <h2>日志检索条件</h2>
      <span class="bank-card-meta">支持服务、级别、关键字与 Trace ID 组合检索</span>
    </div>
    <div class="bank-card-body">
      <form class="bank-form-grid" @submit.prevent="emit('applyLogFilters')">
        <label class="bank-field"
          ><span>服务</span>
          <select v-model="logFilters.service" class="bank-select" aria-label="日志服务筛选">
            <option value="all">全部服务</option>
            <option v-for="svc in knownServices" :key="svc" :value="svc">{{ svc }}</option>
          </select>
        </label>
        <label class="bank-field"
          ><span>日志级别</span>
          <select v-model="logFilters.level" class="bank-select" aria-label="日志级别筛选">
            <option value="all">全部级别</option>
            <option value="ERROR">ERROR</option>
            <option value="WARN">WARN</option>
            <option value="INFO">INFO</option>
          </select>
        </label>
        <label class="bank-field"
          ><span>Trace ID</span
          ><input v-model.trim="logFilters.trace_id" class="bank-input bank-mono" type="text" placeholder="tr-cbs-001"
        /></label>
        <label class="bank-field span-2"
          ><span>关键字</span
          ><input
            v-model="logFilters.keyword"
            class="bank-input"
            type="search"
            placeholder="例如：timeout / 连接池 / Connection"
        /></label>
        <div class="bank-field bank-justify-end">
          <span>&nbsp;</span>
          <div class="bank-actions">
            <button type="submit" class="bank-btn is-primary" :disabled="busy === 'logs'">
              {{ busy === 'logs' ? '检索中…' : '查询日志' }}</button><button
              type="button"
              class="bank-btn"
              @click="emit('resetLogFilters')"
            >
              重置
            </button>
          </div>
        </div>
      </form>
    </div>
  </section>

  <section class="bank-card">
    <div class="bank-card-head">
      <h2>日志流</h2>
      <span class="bank-card-meta">命中 {{ logs.length }} 条 · 点击 Trace 打开链路详情</span>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>时间</th>
            <th>级别</th>
            <th>服务 / 主机</th>
            <th>日志内容</th>
            <th>Trace</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="log in logs" :key="log.id">
            <td class="is-nowrap bank-mono">{{ fmtObsTime(log.ts, true) }}</td>
            <td>
              <span class="bank-badge" :class="`is-${LEVEL_TONE[log.level] || 'neutral'}`">{{ log.level }}</span>
            </td>
            <td>
              <span class="bank-cell-main">{{ log.service }}</span><span class="bank-cell-sub">{{
                log.host || '—'
              }}</span>
            </td>
            <td class="bank-log-message">{{ log.message }}</td>
            <td>
              <button
                v-if="log.trace_id"
                type="button"
                class="bank-link-btn bank-mono"
                :disabled="busy === `trace-${log.trace_id}`"
                @click="emit('filterByTrace', log.trace_id)"
              >
                {{ log.trace_id }}</button><span v-else class="bank-muted">—</span>
            </td>
          </tr>
          <tr v-if="!logs.length">
            <td colspan="5"><div class="bank-empty">没有符合条件的日志，请调整筛选条件。</div></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <section class="bank-card">
    <div class="bank-card-head">
      <h2>链路追踪列表</h2>
      <div class="bank-actions">
        <select
          v-model="traceFilters.service"
          class="bank-select bank-w-auto-sm"
          aria-label="链路服务筛选"
          @change="emit('applyTraceFilters')"
        >
          <option value="all">全部服务</option>
          <option v-for="svc in knownServices" :key="svc" :value="svc">{{ svc }}</option>
        </select>
        <select
          v-model="traceFilters.status"
          class="bank-select bank-w-auto-sm"
          aria-label="链路状态筛选"
          @change="emit('applyTraceFilters')"
        >
          <option value="all">全部状态</option>
          <option value="ok">正常</option>
          <option value="error">异常</option>
        </select>
      </div>
    </div>
    <div class="bank-table-wrap">
      <table class="bank-table">
        <thead>
          <tr>
            <th>Trace ID</th>
            <th>入口服务 / 操作</th>
            <th>涉及服务</th>
            <th>耗时</th>
            <th>Span 数</th>
            <th>状态</th>
            <th>开始时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="tr in traces" :key="tr.trace_id">
            <td>
              <button type="button" class="bank-link-btn bank-mono" @click="emit('openTrace', tr.trace_id)">
                {{ tr.trace_id }}
              </button>
            </td>
            <td>
              <span class="bank-cell-main">{{ tr.root_service }}</span><span class="bank-cell-sub bank-mono">{{
                tr.root_operation
              }}</span>
            </td>
            <td>{{ tr.services.join(' → ') }}</td>
            <td class="bank-mono">{{ fmtObsMs(tr.duration_ms) }}</td>
            <td class="bank-mono">{{ tr.span_count }}</td>
            <td>
              <span class="bank-badge" :class="tr.status === 'ok' ? 'is-ok' : 'is-bad'">{{
                tr.status === 'ok' ? '正常' : '异常'
              }}</span>
            </td>
            <td class="is-nowrap">{{ fmtObsTime(tr.started_at, true) }}</td>
          </tr>
          <tr v-if="!traces.length">
            <td colspan="7"><div class="bank-empty">暂无链路数据。</div></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
