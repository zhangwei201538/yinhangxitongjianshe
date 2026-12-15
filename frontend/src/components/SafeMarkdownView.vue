<script setup lang="ts">
import { computed } from 'vue'
import SafeMarkdownInline from '@/components/SafeMarkdownInline.vue'
import { parseSafeMarkdown } from '@/utils/safeMarkdown'

const props = defineProps<{
  content: string
}>()

const blocks = computed(() => parseSafeMarkdown(props.content))
</script>

<template>
  <div class="space-y-3 text-xs leading-relaxed text-ink">
    <p v-if="blocks.length === 0" class="text-ink-subtle">（暂无正文内容）</p>
    <template v-for="(block, idx) in blocks" :key="idx">
      <h1
        v-if="block.kind === 'heading' && block.level === 1"
        class="border-b border-line pb-1.5 text-lg font-bold text-ink-strong"
      >
        <SafeMarkdownInline :tokens="block.tokens" />
      </h1>
      <h2
        v-else-if="block.kind === 'heading' && block.level === 2"
        class="pt-1 text-base font-bold text-ink-strong"
      >
        <SafeMarkdownInline :tokens="block.tokens" />
      </h2>
      <h3 v-else-if="block.kind === 'heading'" class="pt-1 text-sm font-semibold text-ink-strong">
        <SafeMarkdownInline :tokens="block.tokens" />
      </h3>
      <blockquote
        v-else-if="block.kind === 'blockquote'"
        class="border-l-2 border-brand-600 bg-surface-raised px-3 py-2 text-ink-muted"
      >
        <SafeMarkdownInline :tokens="block.tokens" />
      </blockquote>
      <pre v-else-if="block.kind === 'code'" class="code-block"><code>{{ block.content }}</code></pre>
      <hr v-else-if="block.kind === 'hr'" class="border-line" />
      <ul v-else-if="block.kind === 'list' && !block.ordered" class="list-disc space-y-1 pl-5">
        <li v-for="(item, iIdx) in block.items" :key="iIdx">
          <SafeMarkdownInline :tokens="item" />
        </li>
      </ul>
      <ol v-else-if="block.kind === 'list' && block.ordered" class="list-decimal space-y-1 pl-5">
        <li v-for="(item, iIdx) in block.items" :key="iIdx">
          <SafeMarkdownInline :tokens="item" />
        </li>
      </ol>
      <p v-else-if="block.kind === 'paragraph'">
        <SafeMarkdownInline :tokens="block.tokens" />
      </p>
    </template>
  </div>
</template>
