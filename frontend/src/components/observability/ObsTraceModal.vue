<script setup lang="ts">
import type { ObsTraceDetail } from '@/api/obsCollab'
import { fmtObsMs, fmtObsTime } from '@/utils/obsFormat'

defineProps<{
  open: boolean
  traceDetail: ObsTraceDetail | null
  barStyle: (span: { started_at: string | null; duration_ms: number }) => { left: string; width: string }
}>()

const emit = defineEmits<{
  close: []
  filterByTrace: [traceId: string]
}>()
</script>

<template>
  <div
    v-if="open && traceDetail"
    class="bank-modal-backdrop"
    role="dialog"
    aria-modal="true"
    aria-label="链路详情"
    @click.self="emit('close')"
  >
    <div class="bank-modal is-wide">
      <div class="bank-modal-head">
        <h3>链路详情 · {{ traceDetail.trace_id }}</h3>
        <button type="button" class="bank-modal-close" aria-label="关闭链路详情" @click="emit('close')">×</button>
      </div>
      <div class="bank-modal-body">
        <div class="bank-kv-grid bank-mb-14">
          <div class="bank-kv">
            <span>入口服务</span><b>{{ traceDetail.root_service }}</b>
          </div>
          <div class="bank-kv">
            <span>入口操作</span><b class="bank-mono">{{ traceDetail.root_operation }}</b>
          </div>
          <div class="bank-kv">
            <span>总耗时</span><b>{{ fmtObsMs(traceDetail.duration_ms) }}</b>
          </div>
          <div class="bank-kv">
            <span>状态</span
            ><b
              ><span class="bank-badge" :class="traceDetail.status === 'ok' ? 'is-ok' : 'is-bad'">{{
                traceDetail.status === 'ok' ? '正常' : '存在异常 Span'
              }}</span></b
            >
          </div>
          <div class="bank-kv">
            <span>Span 数</span><b>{{ traceDetail.spans.length }}</b>
          </div>
          <div class="bank-kv">
            <span>开始时间</span><b>{{ fmtObsTime(traceDetail.started_at, true) }}</b>
          </div>
        </div>
        <h3 class="bank-section-heading">调用链耗时瀑布</h3>
        <div
          v-for="span in traceDetail.spans"
          :key="span.id"
          class="bank-waterfall-row"
          :class="{ 'is-error': span.status === 'error' }"
        >
          <div class="bank-wf-service">
            {{ span.service }}<span class="bank-wf-sub">{{ span.operation }}</span>
          </div>
          <div class="bank-waterfall-track" :title="`${span.span_id} · ${fmtObsMs(span.duration_ms)}`">
            <span
              class="bank-waterfall-bar"
              :class="{ 'is-error': span.status === 'error' }"
              :style="barStyle(span)"
            ></span>
          </div>
          <div class="bank-mono bank-text-right">{{ fmtObsMs(span.duration_ms) }}</div>
        </div>
        <div class="bank-mt-14">
          <h3 class="bank-section-heading">Span 明细与属性</h3>
          <div class="bank-table-wrap">
            <table class="bank-table">
              <thead>
                <tr>
                  <th>Span ID</th>
                  <th>父 Span</th>
                  <th>服务</th>
                  <th>操作</th>
                  <th>状态</th>
                  <th>耗时</th>
                  <th>属性</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="span in traceDetail.spans" :key="span.id">
                  <td class="bank-mono">{{ span.span_id }}</td>
                  <td class="bank-mono">{{ span.parent_span_id || '—' }}</td>
                  <td>{{ span.service }}</td>
                  <td class="bank-mono">{{ span.operation }}</td>
                  <td>
                    <span class="bank-badge" :class="span.status === 'ok' ? 'is-ok' : 'is-bad'">{{ span.status }}</span>
                  </td>
                  <td class="bank-mono">{{ fmtObsMs(span.duration_ms) }}</td>
                  <td class="bank-mono">{{ JSON.stringify(span.attributes) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div class="bank-modal-foot">
        <button type="button" class="bank-btn" @click="emit('filterByTrace', traceDetail.trace_id)">
          查看该链路日志
        </button>
        <button type="button" class="bank-btn is-primary" @click="emit('close')">关闭</button>
      </div>
    </div>
  </div>
</template>
