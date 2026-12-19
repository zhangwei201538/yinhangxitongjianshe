<script setup lang="ts">
export interface ChangeFreezeWindow {
  active: boolean
  name?: string
  startsAt?: string
  endsAt?: string
  reason?: string
}

defineProps<{
  freezeWindow?: ChangeFreezeWindow | null
}>()
</script>

<template>
  <div
    v-if="freezeWindow && freezeWindow.active"
    class="bank-panel bank-alert-banner is-warning"
    role="alert"
    data-testid="change-freeze-banner"
  >
    <strong>当前处于变更封板期{{ freezeWindow.name ? `：${freezeWindow.name}` : '' }}</strong>
    <p class="bank-muted bank-alert-desc">
      <span v-if="freezeWindow.startsAt || freezeWindow.endsAt">
        窗口：{{ freezeWindow.startsAt || '—' }} 至 {{ freezeWindow.endsAt || '—' }}。
      </span>
      {{ freezeWindow.reason || '封板期内非紧急生产变更将受控拦截，请按应急审批流程处理。' }}
    </p>
  </div>
</template>
