<script setup lang="ts">
import { useUiStore } from '@/stores/ui'

const ui = useUiStore()

function copyDiagnostics(): void {
  const { traceId, isBackendId, source, path, message } = ui.errorFallback
  const label = isBackendId ? 'correlation_id' : 'local_trace_id'
  const payload = `[${label}=${traceId}] source=${source} path=${path} message=${message}`
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    void navigator.clipboard.writeText(payload).catch(() => {})
  }
  ui.notify(`已复制排障信息（${traceId}）`, 'info')
}

function goHome(): void {
  ui.dismissErrorFallback()
  window.location.assign('/')
}
</script>

<template>
  <div
    v-if="ui.errorFallback.visible"
    class="global-error-card"
    role="alert"
    aria-live="assertive"
    data-testid="global-error-fallback"
  >
    <div class="global-error-title">
      页面异常（{{ ui.errorFallback.isBackendId ? '后端追踪号' : '本地追踪号' }}：{{ ui.errorFallback.traceId }}）
    </div>
    <div class="global-error-desc">
      {{ ui.errorFallback.message || '发生未知错误，请复制排障信息或返回首页。' }}
    </div>
    <div class="global-error-meta">
      <span class="font-mono">{{ ui.errorFallback.source }}</span>
      <span class="font-mono">{{ ui.errorFallback.path }}</span>
    </div>
    <div class="global-error-actions">
      <button type="button" class="global-error-btn" data-testid="global-error-copy" @click="copyDiagnostics">
        复制排障信息
      </button>
      <button type="button" class="global-error-btn is-primary" data-testid="global-error-home" @click="goHome">
        返回首页
      </button>
      <button
        type="button"
        class="global-error-btn is-close"
        data-testid="global-error-close"
        @click="ui.dismissErrorFallback()"
      >
        关闭
      </button>
    </div>
  </div>
</template>

<style scoped>
.global-error-card {
  position: fixed;
  top: 16px;
  right: 16px;
  z-index: 90;
  width: min(440px, calc(100vw - 32px));
  background: #ffffff;
  color: #111111;
  border: 2px solid #dc4446;
  border-radius: 6px;
  padding: 14px 16px;
  box-shadow: 0 12px 32px rgb(0 0 0 / 20%);
}

.global-error-title {
  font-size: 13px;
  font-weight: 800;
  color: #8e1b1d;
}

.global-error-desc {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: #1f2937;
  word-break: break-word;
}

.global-error-meta {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11px;
  color: #6b7280;
}

.global-error-actions {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.global-error-btn {
  padding: 4px 10px;
  border-radius: 4px;
  border: 1px solid #111111;
  background: #ffffff;
  color: #111111;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.global-error-btn.is-primary {
  background: #dc4446;
  border-color: #dc4446;
  color: #ffffff;
}

.global-error-btn.is-close {
  border-color: #d1d5db;
  color: #4b5563;
}
</style>
