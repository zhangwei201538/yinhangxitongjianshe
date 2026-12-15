<script setup lang="ts">
import type { MarkdownInlineToken } from '@/utils/safeMarkdown'

defineProps<{
  tokens: MarkdownInlineToken[]
}>()
</script>

<template>
  <template v-for="(tok, tIdx) in tokens" :key="tIdx">
    <code v-if="tok.kind === 'code'" class="code-inline">{{ tok.text }}</code>
    <strong v-else-if="tok.kind === 'bold'">{{ tok.text }}</strong>
    <em v-else-if="tok.kind === 'italic'">{{ tok.text }}</em>
    <a
      v-else-if="tok.kind === 'link'"
      :href="tok.href"
      target="_blank"
      rel="noopener noreferrer"
      class="text-ink-brand underline"
    >
      {{ tok.text }}
    </a>
    <template v-else>{{ tok.text }}</template>
  </template>
</template>
