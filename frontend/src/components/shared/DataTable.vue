<script setup lang="ts">
withDefaults(
  defineProps<{
    loading?: boolean
    empty?: boolean
    loadingText?: string
    emptyText?: string
    colspan?: number
    tableClass?: string
  }>(),
  {
    loading: false,
    empty: false,
    loadingText: '正在加载数据...',
    emptyText: '暂无数据',
    colspan: 10,
    tableClass: 'data-table',
  },
)
</script>

<template>
  <div class="surface-card overflow-hidden">
    <div v-if="$slots.toolbar" class="border-b border-line px-4 py-3">
      <slot name="toolbar" />
    </div>
    <div class="overflow-x-auto">
      <table :class="tableClass">
        <thead>
          <tr>
            <slot name="header" />
          </tr>
        </thead>
        <tbody>
          <tr v-if="loading">
            <td :colspan="colspan" class="px-4 py-8 text-center text-xs text-ink-subtle">
              {{ loadingText }}
            </td>
          </tr>
          <tr v-else-if="empty">
            <td :colspan="colspan" class="px-4 py-8 text-center text-xs text-ink-subtle">
              <slot name="empty">{{ emptyText }}</slot>
            </td>
          </tr>
          <slot v-else />
        </tbody>
      </table>
    </div>
    <slot name="footer" />
  </div>
</template>
