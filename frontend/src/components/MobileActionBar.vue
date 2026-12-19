<script setup lang="ts">
export interface MobileActionItem {
  id: string
  label: string
  tone?: 'default' | 'primary' | 'danger'
  disabled?: boolean
}

withDefaults(
  defineProps<{
    ariaLabel?: string
    actions: MobileActionItem[]
    summary?: string
  }>(),
  {
    ariaLabel: '移动端快捷操作栏',
    summary: '',
  },
)

const emit = defineEmits<{
  (e: 'action', id: string): void
}>()
</script>

<template>
  <nav v-if="actions.length > 0" class="mobile-action-bar" :aria-label="ariaLabel" data-testid="mobile-action-bar">
    <div v-if="summary" class="mobile-action-summary">{{ summary }}</div>
    <div class="mobile-action-row">
      <button
        v-for="item in actions"
        :key="item.id"
        type="button"
        class="mobile-action-btn"
        :class="{
          'is-primary': item.tone === 'primary',
          'is-danger': item.tone === 'danger',
        }"
        :disabled="item.disabled"
        :data-testid="`mobile-action-${item.id}`"
        @click="emit('action', item.id)"
      >
        {{ item.label }}
      </button>
    </div>
  </nav>
</template>

<style scoped>
.mobile-action-bar {
  display: none;
}

@media (max-width: 767px) {
  .mobile-action-bar {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 90;
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px 12px max(10px, env(safe-area-inset-bottom));
    background: #ffffff;
    border-top: 2px solid #111111;
    box-shadow: 0 -6px 18px rgb(0 0 0 / 12%);
    max-width: 100vw;
    box-sizing: border-box;
    overflow-x: hidden;
  }

  .mobile-action-summary {
    font-size: 11px;
    color: #4b5563;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .mobile-action-row {
    display: flex;
    gap: 8px;
    width: 100%;
    min-width: 0;
  }

  .mobile-action-btn {
    flex: 1 1 0;
    min-width: 0;
    min-height: 44px;
    padding: 6px 8px;
    border: 1px solid #111111;
    border-radius: 4px;
    background: #ffffff;
    color: #111111;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .mobile-action-btn.is-primary {
    background: #111111;
    color: #ffffff;
  }

  .mobile-action-btn.is-danger {
    background: #b91c1c;
    border-color: #991b1b;
    color: #ffffff;
  }

  .mobile-action-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
}
</style>
