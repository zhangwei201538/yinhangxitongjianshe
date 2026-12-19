<script setup lang="ts">
export interface AuditChainVerifyState {
  ok: boolean
  checked: number
  first_break_id?: number | null
  reason?: string | null
}

withDefaults(
  defineProps<{
    title?: string
    endpoint: string
    result?: AuditChainVerifyState | null
    loading?: boolean
    error?: string
  }>(),
  {
    title: '审计链完整性校验',
    result: null,
    loading: false,
    error: '',
  },
)

const emit = defineEmits<{
  verify: []
}>()
</script>

<template>
  <div class="bank-panel" data-testid="audit-chain-status-card">
    <div class="bank-card-row">
      <div>
        <h3 class="bank-card-title-reset">{{ title }}</h3>
        <p class="bank-muted bank-alert-desc">
          校验端点：<code>{{ endpoint }}</code>
        </p>
      </div>
      <div class="bank-card-row is-tight">
        <span
          class="bank-badge"
          :class="result ? (result.ok ? 'is-ok' : 'is-red') : ''"
          data-testid="audit-chain-status-badge"
        >
          {{ loading ? '校验中...' : result ? (result.ok ? '链完整' : '发现断点') : '未校验' }}
        </span>
        <button type="button" class="bank-btn" :disabled="loading" @click="emit('verify')">
          {{ loading ? '正在校验' : '执行完整性校验' }}
        </button>
      </div>
    </div>

    <p v-if="error" class="bank-muted bank-text-danger bank-mt-8" role="alert">校验失败：{{ error }}</p>
    <p v-else-if="result && result.ok" class="bank-muted bank-mt-8">
      已核验 {{ result.checked }} 条审计记录，哈希链连续且未被篡改。
    </p>
    <p v-else-if="result && !result.ok" class="bank-muted bank-text-danger bank-mt-8" role="alert">
      已核验 {{ result.checked }} 条记录，首个断点 #{{ result.first_break_id ?? '未知' }}
      <span v-if="result.reason">（{{ result.reason }}）</span>
    </p>
  </div>
</template>
