<script setup lang="ts">
import { computed } from 'vue'
import AuthImage from '@/components/AuthImage.vue'
import MermaidDiagram from '@/components/MermaidDiagram.vue'
import SafeMarkdownInline from '@/components/SafeMarkdownInline.vue'
import { parseSafeMarkdown, tokenizeCodeLines, type CodeSyntaxToken } from '@/utils/safeMarkdown'

const props = defineProps<{
  content: string
}>()

const blocks = computed(() => parseSafeMarkdown(props.content))

function tokenClass(kind: CodeSyntaxToken['kind']): string {
  if (kind === 'comment') return 'italic text-ink-subtle'
  if (kind === 'string') return 'text-status-success'
  if (kind === 'keyword') return 'font-semibold text-ink-brand'
  if (kind === 'number') return 'text-status-warning'
  if (kind === 'key') return 'text-status-info font-medium'
  return ''
}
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
      <MermaidDiagram
        v-else-if="block.kind === 'code' && block.lang.toLowerCase() === 'mermaid'"
        :code="block.content"
        compact
      />
      <div v-else-if="block.kind === 'code'" class="rounded-control border border-line bg-surface-raised overflow-hidden">
        <div
          v-if="block.lang"
          class="border-b border-line bg-surface px-3 py-1 font-mono text-[10px] uppercase text-ink-subtle"
        >
          {{ block.lang }}
        </div>
        <pre class="code-block border-0 rounded-none bg-transparent m-0"><code><template
          v-for="(lineTokens, lIdx) in tokenizeCodeLines(block.content, block.lang)"
          :key="lIdx"
        ><template v-if="lIdx > 0">&#10;</template><template v-for="(tok, tIdx) in lineTokens" :key="tIdx"><span :class="tokenClass(tok.kind)">{{ tok.text }}</span></template></template></code></pre>
      </div>
      <AuthImage v-else-if="block.kind === 'image'" :src="block.src" :alt="block.alt" />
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
      <div
        v-else-if="block.kind === 'table'"
        class="overflow-x-auto rounded-control border border-line bg-surface"
      >
        <table class="w-full text-left text-xs">
          <thead class="border-b border-line bg-surface-raised text-ink-muted">
            <tr>
              <th
                v-for="(header, hIdx) in block.headers"
                :key="hIdx"
                scope="col"
                class="px-3 py-2 font-semibold"
              >
                <SafeMarkdownInline :tokens="header" />
              </th>
            </tr>
          </thead>
          <tbody class="divide-y divide-line">
            <tr v-for="(row, rIdx) in block.rows" :key="rIdx">
              <td v-for="(cell, cIdx) in row" :key="cIdx" class="px-3 py-2 text-ink">
                <SafeMarkdownInline :tokens="cell" />
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="block.kind === 'paragraph'">
        <SafeMarkdownInline :tokens="block.tokens" />
      </p>
    </template>
  </div>
</template>
