<script setup lang="ts">
withDefaults(
  defineProps<{
    tone?: 'success' | 'warning' | 'danger' | 'info' | 'neutral'
    label: string
  }>(),
  { tone: 'neutral' },
)
</script>

<template>
  <span class="status-badge" :class="`status-badge-${tone}`">{{ label }}</span>
</template>
