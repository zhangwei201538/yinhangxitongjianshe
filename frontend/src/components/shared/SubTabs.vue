<script setup lang="ts">
import type { Component } from 'vue'

export interface SubTabItem {
  key: string
  label: string
  count?: number
  testid?: string
  icon?: Component
}

withDefaults(
  defineProps<{
    modelValue: string
    tabs: ReadonlyArray<SubTabItem>
    ariaLabel?: string
  }>(),
  {
    ariaLabel: '子页面标签',
  },
)

const emit = defineEmits<{
  (event: 'update:modelValue', value: string): void
}>()
</script>

<template>
  <div class="result-tabs flex-wrap" role="tablist" :aria-label="ariaLabel">
    <button
      v-for="tab in tabs"
      :key="tab.key"
      type="button"
      role="tab"
      :data-testid="tab.testid"
      class="result-tab flex items-center gap-1.5"
      :class="{ 'result-tab-active': modelValue === tab.key }"
      :aria-selected="modelValue === tab.key"
      @click="emit('update:modelValue', tab.key)"
    >
      <component :is="tab.icon" v-if="tab.icon" class="h-3.5 w-3.5" aria-hidden="true" />
      <span>{{ tab.label }}</span>
      <span v-if="tab.count !== undefined" class="tabular-mono text-[11px] opacity-80">({{ tab.count }})</span>
    </button>
  </div>
</template>
