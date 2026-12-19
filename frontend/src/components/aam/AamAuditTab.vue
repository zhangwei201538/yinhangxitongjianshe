<script setup lang="ts">
import type { AamAuditItem, AamAuditVerifyResult } from '@/api/aamPortal'
import { fmtTime } from '@/utils/time'

defineProps<{
  audits: AamAuditItem[]
  auditFilter: string
  auditVerifyResult: AamAuditVerifyResult | null
  isAdmin: boolean
}>()

const emit = defineEmits<{
  'update:auditFilter': [value: string]
  verifyAuditChain: []
  filterChange: []
}>()

function onFilterChange(event: Event) {
  const target = event.target as HTMLSelectElement
  emit('update:auditFilter', target.value)
  emit('filterChange')
}
</script>

<template>
  <section class="bank-section" aria-label="登录与身份治理审计">
    <div class="bank-page-head">
      <div>
        <p class="bank-kicker">不可篡改哈希链审计日志</p>
        <h1>登录与身份治理审计</h1>
      </div>
      <div class="bank-form-actions">
        <button
          v-if="isAdmin"
          type="button"
          class="bank-btn"
          aria-label="校验审计哈希链完整性"
          @click="emit('verifyAuditChain')"
        >
          校验审计链
        </button>
        <span
          v-if="auditVerifyResult"
          class="bank-badge"
          :class="auditVerifyResult.ok ? 'is-ok' : 'is-red'"
          role="status"
          aria-live="polite"
        >
          {{
            auditVerifyResult.ok
              ? `链完整 (${auditVerifyResult.checked} 条)`
              : `断点 #${auditVerifyResult.first_break_id}`
          }}
        </span>
        <select :value="auditFilter" class="bank-select" aria-label="按审计状态筛选" @change="onFilterChange">
          <option value="">全部状态</option>
          <option value="success">成功 (success)</option>
          <option value="blocked">拦截 (blocked)</option>
          <option value="failed">失败 (failed)</option>
        </select>
      </div>
    </div>

    <div class="bank-panel">
      <table class="bank-table" aria-label="登录与身份治理审计日志表">
        <thead>
          <tr>
            <th>ID</th>
            <th>时间</th>
            <th>事件</th>
            <th>操作人</th>
            <th>客户端</th>
            <th>状态</th>
            <th>摘要哈希</th>
            <th>详情</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="a in audits" :key="a.id">
            <td class="mono">#{{ a.id }}</td>
            <td class="mono">{{ fmtTime(a.created_at) }}</td>
            <td class="mono">{{ a.event_type }}</td>
            <td>{{ a.actor }}</td>
            <td class="mono">{{ a.client_id || '—' }}</td>
            <td>
              <span class="bank-badge" :class="a.status === 'success' ? 'is-ok' : 'is-red'">
                {{ a.status }}
              </span>
            </td>
            <td class="mono">{{ (a.entry_hash || '').slice(0, 14) }}…</td>
            <td>{{ a.detail }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</template>
